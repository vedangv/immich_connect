import json
import logging
import os

import pytest

from helpers import FAKE_KEY, FakeImmich, FakeRunner, jpeg, make_package, rewrite_record, sha1
from ready_to_post.immich import ImmichClient
from ready_to_post.service import Config, run

URL = "http://immich.test:2283/api"


@pytest.fixture
def env(tmp_path):
    outbox = tmp_path / "outbox"
    outbox.mkdir()
    key = tmp_path / "immich.key"
    key.write_text(FAKE_KEY + "\n")
    key.chmod(0o600)
    state = tmp_path / "state"
    cfg = Config(immich_url=URL, immich_key_file=str(key), outbox_dir=str(outbox), state_dir=str(state))
    fake, runner = FakeImmich(), FakeRunner()
    return type("Env", (), dict(cfg=cfg, outbox=outbox, fake=fake, runner=runner, tmp=tmp_path,
                                call=lambda self, folder, **kw: run(
                                    self.cfg, str(folder), **{"post_id": "post-0001", "revision": 3, **kw},
                                    transport=self.fake, runner=self.runner)))()


def test_happy_path_uploads_albums_and_sends_to_telegram(env):
    folder = make_package(env.outbox, n=3)
    out = env.call(folder)
    assert out["status"] == "complete", out
    assert [i["asset_id"] is not None for i in out["images"]] == [True] * 3
    assert env.fake.count("POST", "/api/assets") == 3
    album = next(iter(env.fake.albums.values()))
    assert album["albumName"] == "Ready to Post" and len(album["assets"]) == 3
    assert out["album"]["created"] is True
    texts = [m["text"] for m in env.runner.sent]
    assert sum(t.count("MEDIA:") for t in texts) == 3
    joined = "\n".join(texts)
    assert "Indian roller at first light" in joined and "A bird, frame 2." in joined and "#wildlife" in joined
    assert all(m["argv"][:4] == ["hermes", "send", "--to", "telegram"] for m in env.runner.sent)
    assert out["telegram"]["sent"] is True


def test_refusals_upload_nothing_and_contact_nobody(env, tmp_path):
    folder = make_package(env.outbox)
    (folder / "02.jpg").write_bytes(jpeg(999))
    out = env.call(folder)
    assert out["status"] == "refused" and "02.jpg" in out["error"]
    assert env.fake.calls == [] and env.runner.sent == []
    nopj = make_package(env.outbox, pkg="99999999")
    (nopj / "package.json").unlink()
    assert env.call(nopj)["status"] == "refused"
    assert env.fake.calls == []


def test_missing_revision_and_extra_file_refuse(env):
    f1 = make_package(env.outbox, pkg="aaaaaaaa")
    rewrite_record(f1, revision=None)
    f2 = make_package(env.outbox, pkg="bbbbbbbb")
    (f2 / "extra.txt").write_text("x")
    for f in (f1, f2):
        assert env.call(f)["status"] == "refused"
    assert env.fake.calls == [] and env.runner.sent == []


def test_the_revision_the_owner_approved_is_checked(env):
    folder = make_package(env.outbox, revision=3)
    out = env.call(folder, revision=2)
    assert out["status"] == "refused" and "revision" in out["error"]
    assert env.fake.calls == []


def test_a_folder_outside_the_outbox_is_refused(env):
    folder = make_package(env.tmp / "elsewhere")
    assert env.call(folder)["status"] == "refused"
    assert env.fake.calls == []


def test_dry_run_validates_and_touches_nothing(env):
    out = env.call(make_package(env.outbox), dry_run=True)
    assert out["status"] == "dry_run" and out["images"][0]["name"] == "01.jpg"
    assert env.fake.calls == [] and env.runner.sent == []


def test_dedup_images_already_in_immich_are_not_uploaded(env):
    folder = make_package(env.outbox, n=3)
    existing = (folder / "02.jpg").read_bytes()
    known_id = env.fake.add_asset(existing)
    out = env.call(folder)
    assert out["status"] == "complete"
    assert env.fake.count("POST", "/api/assets") == 2          # 01 and 03 only
    assert out["images"][1]["asset_id"] == known_id and out["images"][1]["uploaded"] is False
    album = next(iter(env.fake.albums.values()))
    assert known_id in album["assets"]


def test_a_duplicate_found_only_at_upload_time_is_still_fine(env):
    folder = make_package(env.outbox, n=1)
    data = (folder / "01.jpg").read_bytes()
    env.fake.add_asset(data)
    # the check is skipped by a server that races: simulate by making bulk-check blind
    original = env.fake.__call__
    def blind(method, url, headers, body, timeout):
        if url.endswith("/assets/bulk-upload-check"):
            return 200, json.dumps({"results": [{"id": "01.jpg", "action": "accept"}]}).encode()
        return original(method, url, headers, body, timeout)
    out = run(env.cfg, str(folder), post_id="post-0001", revision=3, transport=blind,
              runner=env.runner)
    assert out["status"] == "complete" and out["images"][0]["asset_id"]


def test_a_trashed_duplicate_is_reported_not_resurrected(env):
    folder = make_package(env.outbox, n=2)
    env.fake.add_asset((folder / "01.jpg").read_bytes(), trashed=True)
    out = env.call(folder)
    assert out["status"] == "partial"
    assert "trash" in out["images"][0]["error"] and out["images"][1]["asset_id"]
    assert env.runner.sent == []                                   # nothing sent while incomplete


def test_album_found_is_reused_not_recreated(env):
    existing = env.fake.add_album("Ready to Post")
    out = env.call(make_package(env.outbox, n=2))
    assert out["album"] == {"id": existing, "name": "Ready to Post", "created": False}
    assert env.fake.count("POST", "/api/albums") == 0
    assert len(env.fake.albums[existing]["assets"]) == 2


def test_album_created_when_absent_and_named_from_config(env):
    env.cfg.album_name = "Queue"
    out = env.call(make_package(env.outbox, n=1))
    assert out["album"]["created"] is True and out["album"]["name"] == "Queue"
    assert env.fake.count("POST", "/api/albums") == 1


def test_rerun_uploads_nothing_adds_nothing_and_sends_nothing_again(env):
    folder = make_package(env.outbox, n=2)
    first = env.call(folder)
    sent = len(env.runner.sent)
    second = env.call(folder)
    assert first["status"] == second["status"] == "complete"
    assert env.fake.count("POST", "/api/assets") == 2           # not 4
    assert env.fake.count("POST", "/api/albums") == 1
    album = next(iter(env.fake.albums.values()))
    assert len(album["assets"]) == 2
    assert len(env.runner.sent) == sent                         # Telegram not repeated
    assert second["telegram"]["sent"] is True and second["telegram"]["already"] is True
    assert env.call(folder, resend=True)["telegram"]["already"] is False
    assert len(env.runner.sent) == 2 * sent


def test_rerun_without_state_still_does_not_double_upload_or_add(env, tmp_path):
    folder = make_package(env.outbox, n=2)
    env.call(folder)
    for p in (tmp_path / "state").glob("*"):
        p.unlink()
    again = env.call(folder)
    assert env.fake.count("POST", "/api/assets") == 2
    assert len(next(iter(env.fake.albums.values()))["assets"]) == 2
    assert again["status"] == "complete"


def test_partial_failure_then_retry(env):
    folder = make_package(env.outbox, n=3)
    env.fake.fail_uploads_for = {"02.jpg"}
    first = env.call(folder)
    assert first["status"] == "partial"
    assert [i["asset_id"] is not None for i in first["images"]] == [True, False, True]
    assert first["images"][1]["name"] == "02.jpg" and "upload failed" in first["images"][1]["error"]
    assert "02.jpg" in first["message"]
    assert env.fake.albums == {}                                        # no half carousel in the album
    assert env.runner.sent == []
    env.fake.fail_uploads_for = set()
    second = env.call(folder)
    assert second["status"] == "complete"
    uploads_ok = len(env.fake.assets)
    assert uploads_ok == 3
    assert len(next(iter(env.fake.albums.values()))["assets"]) == 3
    assert sum(m["text"].count("MEDIA:") for m in env.runner.sent) == 3
    assert env.fake.count("POST", "/api/albums") == 1


def test_immich_down_is_a_clean_error_and_sends_nothing(env):
    env.fake.fail_all = True
    out = env.call(make_package(env.outbox))
    assert out["status"] == "error" and env.runner.sent == []


def test_telegram_failure_keeps_immich_done_and_retries_only_telegram(env):
    folder = make_package(env.outbox, n=2)
    env.runner.fail_when = lambda text: "MEDIA:" in text and "02.jpg" in text
    first = env.call(folder)
    assert first["status"] == "partial" and first["telegram"]["sent"] is False
    assert "02.jpg" in first["telegram"]["error"] or first["telegram"]["error"]
    n_assets = env.fake.count("POST", "/api/assets")
    env.runner.fail_when = lambda text: False
    second = env.call(folder)
    assert second["status"] == "complete" and env.fake.count("POST", "/api/assets") == n_assets
    media = [m["text"] for m in env.runner.sent if "MEDIA:" in m["text"]]
    assert len(media) == 2 and len(set(media)) == 2           # 01 was not sent twice


def test_reply_mode_returns_content_and_sends_nothing(env):
    env.cfg.delivery = "reply"
    out = env.call(make_package(env.outbox, n=2))
    assert out["status"] == "complete" and env.runner.sent == []
    assert out["telegram"]["mode"] == "reply"
    assert out["reply"].count("MEDIA:") == 2 and "Indian roller" in out["reply"]


def test_delivery_none_and_target_must_be_telegram(env):
    env.cfg.delivery = "none"
    assert env.call(make_package(env.outbox))["status"] == "complete" and env.runner.sent == []
    env.cfg.delivery, env.cfg.telegram_target = "hermes_send", "discord:#ops"
    out = env.call(make_package(env.outbox, pkg="cafe0001"))
    assert out["status"] == "error" and env.runner.sent == []


def long_caption() -> str:
    """Caption whose second Telegram chunk starts with a line beginning '--help'.

    The first message is "Ready to post (post-0001, revision 3)\n\nCaption:\n" (48 chars)
    plus 47 filler lines of 81 chars = 3855, which fits under the 3900 limit; the 68-char
    '--help' line does not, so it opens the next chunk.
    """
    from ready_to_post.service import _chunks
    head = "Ready to post (post-0001, revision 3)\n\nCaption:\n"
    caption = ("x" * 80 + "\n") * 47 + "--help " + "y" * 60 + "\n#tag"
    assert any(c.startswith("--help") for c in _chunks(head + caption))
    return caption


def text_messages(env):
    return [m for m in env.runner.sent if "MEDIA:" not in m["text"]]


def test_every_hermes_send_text_follows_a_double_dash_so_it_cannot_be_a_flag(env):
    env.call(make_package(env.outbox, n=2, caption=long_caption()))
    assert env.runner.sent
    for m in env.runner.sent:
        assert m["argv"][-2] == "--" and m["argv"][-3] == "telegram"


def test_a_multi_chunk_caption_has_a_chunk_that_starts_with_a_flag_and_all_arrive(env):
    env.call(make_package(env.outbox, n=1, caption=long_caption()))
    chunks = [m["text"] for m in text_messages(env)]
    assert any(c.startswith("--help") for c in chunks), [c[:12] for c in chunks]
    assert all(len(c) <= 3900 for c in chunks)
    assert "".join(chunks).count("x" * 80) == 47          # nothing lost in the split
    assert all(m["argv"][-2] == "--" for m in env.runner.sent)


def test_long_alt_text_for_many_images_is_split_under_the_limit_and_complete(env):
    out = env.call(make_package(env.outbox, n=20, alt_len=60))
    assert out["status"] == "complete"
    alts = [m["text"] for m in text_messages(env) if m["text"].startswith("Alt text:") or "jpg: A bird" in m["text"]]
    assert len(alts) >= 2 and all(len(a) <= 3900 for a in alts)
    joined = "\n".join(alts)
    assert all(f"{n:02d}.jpg: A bird" in joined for n in range(1, 21))
    assert out["telegram"]["sent"] is True


def test_a_failed_image_stops_delivery_and_a_retry_resumes_in_order(env):
    folder = make_package(env.outbox, n=3)
    env.runner.fail_when = lambda text: "01.jpg" in text and "MEDIA:" in text
    first = env.call(folder)
    assert first["status"] == "partial" and first["telegram"]["sent"] is False
    assert env.runner.sent == []                              # 02 and 03 were NOT sent ahead of 01
    env.runner.fail_when = lambda text: False
    env.call(folder)
    order = [m["text"] for m in env.runner.sent if "MEDIA:" in m["text"]]
    assert [o.rsplit("/", 1)[1] for o in order] == ["01.jpg", "02.jpg", "03.jpg"]
    env.runner.fail_when = lambda text: False
    assert len(order) == 3


def test_a_failure_midway_resumes_from_that_image(env):
    folder = make_package(env.outbox, n=3)
    env.runner.fail_when = lambda text: "02.jpg" in text and "MEDIA:" in text
    env.call(folder)
    assert [m["text"].rsplit("/", 1)[1] for m in env.runner.sent] == ["01.jpg"]
    env.runner.fail_when = lambda text: False
    env.call(folder)
    media = [m["text"].rsplit("/", 1)[1] for m in env.runner.sent if "MEDIA:" in m["text"]]
    assert media == ["01.jpg", "02.jpg", "03.jpg"]


def test_post_id_and_revision_are_optional_but_must_match_when_given(env):
    folder = make_package(env.outbox)
    for kw in ({"post_id": "other"}, {"revision": 2}, {"post_id": ""}, {"revision": 0}):
        assert env.call(folder, **kw)["status"] == "refused"
    assert env.fake.calls == [] and env.runner.sent == []
    assert env.call(folder, post_id=None, revision=None)["status"] == "complete"


def test_an_approval_hook_that_says_no_refuses_before_anything_is_uploaded(env):
    folder = make_package(env.outbox, revision=3)
    env.cfg.approval_check = "required"
    seen = []
    def stale(post_id, revision):
        seen.append((post_id, revision))
        return "the newest approved revision is 4, not 3"
    out = env.call(folder, approval=stale)
    assert out["status"] == "refused" and "4" in out["error"] and seen == [("post-0001", 3)]
    assert env.fake.calls == [] and env.runner.sent == []
    assert env.call(folder, approval=lambda p, r: None)["status"] == "complete"


def test_required_approval_without_a_hook_fails_closed_and_off_needs_none(env):
    folder = make_package(env.outbox)
    env.cfg.approval_check = "required"
    out = env.call(folder)
    assert out["status"] == "refused" and "approval" in out["error"]
    assert env.fake.calls == []
    env.cfg.approval_check = "off"
    assert env.call(folder)["status"] == "complete"


def test_an_approval_hook_that_raises_refuses(env):
    env.cfg.approval_check = "required"
    def broken(post_id, revision):
        raise RuntimeError("down")
    out = env.call(make_package(env.outbox), approval=broken)
    assert out["status"] == "refused" and env.fake.calls == []


def test_no_album_is_touched_until_every_image_is_uploaded(env):
    folder = make_package(env.outbox, n=3)
    env.fake.fail_uploads_for = {"03.jpg"}
    env.call(folder)
    assert env.fake.albums == {}
    env.fake.fail_uploads_for = set()
    out = env.call(folder)
    assert out["status"] == "complete" and len(next(iter(env.fake.albums.values()))["assets"]) == 3


def test_no_key_in_result_logs_or_errors(env, caplog):
    caplog.set_level(logging.DEBUG)
    env.fake.echo_key_in_errors = True
    env.fake.fail_uploads_for = {"02.jpg"}
    out = env.call(make_package(env.outbox, n=2))
    env.fake.fail_all = True
    out2 = env.call(make_package(env.outbox, pkg="cafe0002", revision=4), revision=4)
    for text in (json.dumps(out), json.dumps(out2), caplog.text):
        assert FAKE_KEY not in text
    for p in (env.tmp / "state").glob("*"):
        assert FAKE_KEY not in p.read_text()


def test_bad_key_file_is_a_clean_error(env):
    os.chmod(env.cfg.immich_key_file, 0o644)
    out = env.call(make_package(env.outbox))
    assert out["status"] == "error" and "600" in out["error"] and FAKE_KEY not in json.dumps(out)
    assert env.fake.calls == []


def test_missing_config_is_a_clean_error(env):
    env.cfg.immich_url = ""
    assert env.call(make_package(env.outbox))["status"] == "error"
