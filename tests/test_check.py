"""ready-to-post-mcp --check: checks a setup and never uploads or sends."""
import json

from helpers import FAKE_KEY, FakeImmich
from ready_to_post.check import FAIL, OK, WARN, check, report
from ready_to_post.service import Config

TOKEN = "123456:FAKE-token-not-real_abcdefghijklmnop"


def tg(method, url, headers, body, timeout):
    assert url.endswith("/getMe")
    return 200, json.dumps({"ok": True, "result": {"username": "my_post_bot"}}).encode()


def setup(tmp_path, **over):
    key = tmp_path / "immich.key"
    key.write_text(FAKE_KEY + "\n")
    key.chmod(0o600)
    token = tmp_path / "bot.token"
    token.write_text(TOKEN + "\n")
    token.chmod(0o600)
    (tmp_path / "outbox").mkdir()
    (tmp_path / "photos").mkdir()
    values = dict(immich_url="http://immich.test:2283/api", immich_key_file=str(key),
                  outbox_dir=str(tmp_path / "outbox"), state_dir=str(tmp_path / "state"),
                  source_dir=str(tmp_path / "photos"), delivery="telegram_bot",
                  telegram_bot_token_file=str(token), telegram_chat_id="42")
    values.update(over)
    return Config(**values)


def test_a_good_setup_passes_and_touches_nothing(tmp_path, capsys):
    fake = FakeImmich()
    results = check(setup(tmp_path), transport=fake, telegram_transport=tg)
    assert all(s != FAIL for s, _ in results), results
    assert any("@my_post_bot" in m for _, m in results)
    assert [c for c in fake.calls if c[0] != "GET"] == []          # read-only: no upload, no album created
    assert report(results) == 0
    printed = capsys.readouterr().out
    assert FAKE_KEY not in printed and TOKEN not in printed and "All set." in printed


def test_problems_are_reported(tmp_path, capsys):
    cfg = setup(tmp_path, outbox_dir=str(tmp_path / "missing"), source_dir="", telegram_chat_id="@me")
    (tmp_path / "immich.key").chmod(0o644)
    statuses = [s for s, _ in check(cfg, transport=FakeImmich(), telegram_transport=tg)]
    assert statuses.count(FAIL) >= 3 and WARN in statuses
    assert report(check(cfg, transport=FakeImmich(), telegram_transport=tg)) == 1
    assert "problem(s) to fix" in capsys.readouterr().out


def test_http_mode_checks_the_secret_and_hosts(tmp_path):
    cfg = setup(tmp_path)
    short = check(cfg, http=True, env={"READY_TO_POST_HTTP_SECRET": "short"}, transport=FakeImmich(),
                  telegram_transport=tg)
    assert any(s == FAIL and "SECRET" in m for s, m in short)
    assert any(s == WARN and "ALLOWED_HOSTS" in m for s, m in short)
    good = check(cfg, http=True, env={"READY_TO_POST_HTTP_SECRET": "a" * 40,
                                      "READY_TO_POST_ALLOWED_HOSTS": "box.tailnet.ts.net"},
                 transport=FakeImmich(), telegram_transport=tg)
    assert all(s == OK for s, m in good if "SECRET" in m or "allowed" in m)
