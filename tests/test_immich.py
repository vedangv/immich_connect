import logging
import os
import stat
import pytest

from helpers import FAKE_KEY, FakeImmich, jpeg, sha1
from ready_to_post.immich import ImmichClient, ImmichError, read_key_file

URL = "http://immich.test:2283/api"


def client(fake, **kw):
    return ImmichClient(URL, FAKE_KEY, transport=fake, **kw)


def test_key_file_must_be_mode_600_and_is_stripped(tmp_path):
    path = tmp_path / "key"
    path.write_text(FAKE_KEY + "\n")
    path.chmod(0o600)
    assert read_key_file(path) == FAKE_KEY
    path.chmod(0o640)
    with pytest.raises(ImmichError) as exc:
        read_key_file(path)
    assert FAKE_KEY not in str(exc.value) and "600" in str(exc.value)
    path.chmod(0o604)
    with pytest.raises(ImmichError):
        read_key_file(path)


def test_key_file_missing_empty_or_symlink(tmp_path):
    with pytest.raises(ImmichError):
        read_key_file(tmp_path / "nope")
    empty = tmp_path / "empty"
    empty.write_text("\n")
    empty.chmod(0o600)
    with pytest.raises(ImmichError):
        read_key_file(empty)
    real = tmp_path / "real"
    real.write_text(FAKE_KEY)
    real.chmod(0o600)
    link = tmp_path / "link"
    os.symlink(real, link)
    with pytest.raises(ImmichError):
        read_key_file(link)


def test_url_must_be_http_or_https():
    with pytest.raises(ImmichError):
        ImmichClient("file:///etc/passwd", FAKE_KEY)
    with pytest.raises(ImmichError):
        ImmichClient("http://u:p@host/api", FAKE_KEY)


def test_bulk_check_reports_duplicates_with_their_asset_ids():
    fake = FakeImmich()
    known = jpeg(1)
    aid = fake.add_asset(known)
    out = client(fake).bulk_check({"01.jpg": sha1(known), "02.jpg": sha1(jpeg(2))})
    assert out["01.jpg"] == {"duplicate": True, "asset_id": aid, "trashed": False}
    assert out["02.jpg"] == {"duplicate": False}
    assert fake.seen_headers[0]["x-api-key"] == FAKE_KEY


def test_upload_sends_checksum_and_returns_created_then_duplicate():
    fake = FakeImmich()
    data = jpeg(3)
    c = client(fake)
    first = c.upload("03.jpg", data, sha1(data))
    again = c.upload("03.jpg", data, sha1(data))
    assert first["status"] == "created" and again == {"id": first["id"], "status": "duplicate"}
    assert fake.seen_headers[0]["x-immich-checksum"] == sha1(data)


def test_find_album_by_exact_name_only_and_oldest_wins():
    fake = FakeImmich()
    fake.add_album("Ready to Post 2", "2026-01-01T00:00:00Z")
    newer = fake.add_album("Ready to Post", "2026-05-01T00:00:00Z")
    older = fake.add_album("Ready to Post", "2026-02-01T00:00:00Z")
    assert client(fake).find_album("Ready to Post") == older
    assert newer != older
    assert client(fake).find_album("Nothing") is None


def test_create_album_and_add_assets_reports_duplicates_as_present():
    fake = FakeImmich()
    c = client(fake)
    album = c.create_album("Ready to Post")
    a1, a2 = fake.add_asset(jpeg(1)), fake.add_asset(jpeg(2))
    first = c.add_to_album(album, [a1, a2])
    second = c.add_to_album(album, [a1, a2])
    assert first == {a1: "added", a2: "added"} and second == {a1: "already", a2: "already"}


def test_errors_never_carry_the_key(caplog):
    fake = FakeImmich()
    fake.fail_all = fake.echo_key_in_errors = True
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ImmichError) as exc:
        client(fake).find_album("Ready to Post")
    assert FAKE_KEY not in str(exc.value)
    assert FAKE_KEY not in caplog.text
    assert "500" in str(exc.value)


def test_a_wrong_key_is_a_clear_error_without_the_key():
    fake = FakeImmich(key="the-real-one")
    with pytest.raises(ImmichError) as exc:
        client(fake).find_album("x")
    assert "401" in str(exc.value) and FAKE_KEY not in str(exc.value)


def test_network_failure_is_an_immich_error_without_the_key():
    def down(*a, **k):
        raise OSError(f"connection refused while sending {FAKE_KEY}")
    with pytest.raises(ImmichError) as exc:
        ImmichClient(URL, FAKE_KEY, transport=down).find_album("x")
    assert FAKE_KEY not in str(exc.value)


def test_album_name_is_filtered_client_side_whatever_the_server_does():
    fake = FakeImmich()                      # the mock ignores ?name= and returns every album
    fake.add_album("Holiday")
    fake.add_album("ready to post")          # exact match only: case differs
    target = fake.add_album("Ready to Post")
    assert client(fake).find_album("Ready to Post") == target
    assert client(fake).find_album("Ready") is None
