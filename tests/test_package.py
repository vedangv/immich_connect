import json
import os
import pytest

from helpers import jpeg, make_package, rewrite_record, sha256
from ready_to_post.package import PackageRefused, load_package


def refusal(folder, **kw) -> str:
    with pytest.raises(PackageRefused) as exc:
        load_package(folder, **kw)
    return str(exc.value)


def test_a_complete_package_loads(tmp_path):
    pkg = load_package(make_package(tmp_path, n=3))
    assert [i.name for i in pkg.images] == ["01.jpg", "02.jpg", "03.jpg"]
    assert pkg.post_id == "post-0001" and pkg.revision == 3
    assert pkg.caption.startswith("Indian roller")
    assert pkg.hashtags == ["#indianroller", "#wildlife", "#birdphotography"]
    assert pkg.alt_text == ["A bird, frame 1.", "A bird, frame 2.", "A bird, frame 3."]
    assert pkg.images[0].sha1 and len(pkg.images[0].sha1) == 40
    assert len(pkg.package_key) == 64


def test_refuses_a_missing_folder_and_a_file(tmp_path):
    assert "not a folder" in refusal(tmp_path / "nope")
    (tmp_path / "f").write_text("x")
    assert "not a folder" in refusal(tmp_path / "f")


def test_refuses_without_package_json(tmp_path):
    folder = make_package(tmp_path)
    (folder / "package.json").unlink()
    assert "package.json" in refusal(folder)


def test_refuses_unparseable_or_foreign_package_json(tmp_path):
    folder = make_package(tmp_path)
    (folder / "package.json").write_text("{not json")
    assert "package.json" in refusal(folder)
    folder2 = make_package(tmp_path, pkg="22222222")
    rewrite_record(folder2, schema="something-else/1")
    assert "schema" in refusal(folder2)


def test_refuses_a_sha256_mismatch(tmp_path):
    folder = make_package(tmp_path)
    (folder / "02.jpg").write_bytes(jpeg(seed=999))
    msg = refusal(folder)
    assert "02.jpg" in msg and "SHA-256" in msg


def test_refuses_an_extra_file(tmp_path):
    folder = make_package(tmp_path)
    (folder / "notes.txt").write_text("hi")
    assert "unexpected" in refusal(folder) and "notes.txt" in refusal(folder)


def test_refuses_an_extra_image_and_a_hidden_file(tmp_path):
    folder = make_package(tmp_path)
    (folder / "03.jpg").write_bytes(jpeg(5))
    assert "03.jpg" in refusal(folder)
    folder2 = make_package(tmp_path, pkg="33333333")
    (folder2 / ".hidden").write_text("x")
    assert ".hidden" in refusal(folder2)


def test_refuses_a_missing_image_file(tmp_path):
    folder = make_package(tmp_path)
    (folder / "02.jpg").unlink()
    assert "missing" in refusal(folder) and "02.jpg" in refusal(folder)


@pytest.mark.parametrize("change", [
    {"revision": None}, {"revision": 0}, {"revision": "3"}, {"revision": True}, {"revision": -1},
    {"post_id": ""}, {"post_id": None},
])
def test_refuses_when_the_revision_is_not_named(tmp_path, change):
    folder = make_package(tmp_path)
    rewrite_record(folder, **change)
    msg = refusal(folder)
    assert "revision" in msg or "post_id" in msg or "schema" in msg or "published" in msg


def test_refuses_a_missing_revision_key(tmp_path):
    folder = make_package(tmp_path)
    record = json.loads((folder / "package.json").read_text())
    del record["revision"]
    (folder / "package.json").write_text(json.dumps(record))
    assert "revision" in refusal(folder)


def test_refuses_a_package_already_marked_published(tmp_path):
    folder = make_package(tmp_path)
    rewrite_record(folder, published=True)
    assert "published" in refusal(folder)


def test_expected_post_and_revision_must_match(tmp_path):
    folder = make_package(tmp_path, revision=3)
    assert load_package(folder, expect_revision=3, expect_post_id="post-0001")
    assert "revision" in refusal(folder, expect_revision=4)
    assert "post" in refusal(folder, expect_post_id="other")


def test_caption_and_alt_text_must_match_the_record(tmp_path):
    folder = make_package(tmp_path)
    (folder / "caption.txt").write_text("changed after approval\n")
    assert "caption.txt" in refusal(folder)
    folder2 = make_package(tmp_path, pkg="44444444")
    (folder2 / "alt-text.txt").write_text("01.jpg: edited\n02.jpg: edited\n")
    assert "alt-text.txt" in refusal(folder2)


def test_refuses_images_with_metadata_or_too_big(tmp_path):
    assert "metadata" in refusal(make_package(tmp_path, exif=True))
    big = make_package(tmp_path, pkg="55555555")
    data = jpeg(1, width=6000, height=4000)
    (big / "01.jpg").write_bytes(data)
    record = json.loads((big / "package.json").read_text())
    record["images"][0].update(sha256=sha256(data), bytes=len(data), width=6000, height=4000)
    (big / "package.json").write_text(json.dumps(record))
    assert "too large" in refusal(big)


def test_refuses_a_non_jpeg_and_a_size_that_disagrees(tmp_path):
    folder = make_package(tmp_path)
    data = b"GIF89a" + b"\x00" * 40
    (folder / "01.jpg").write_bytes(data)
    record = json.loads((folder / "package.json").read_text())
    record["images"][0].update(sha256=sha256(data), bytes=len(data))
    (folder / "package.json").write_text(json.dumps(record))
    assert "JPEG" in refusal(folder)


def test_refuses_symlinks(tmp_path):
    folder = make_package(tmp_path)
    target = tmp_path / "elsewhere.jpg"
    target.write_bytes((folder / "01.jpg").read_bytes())
    (folder / "01.jpg").unlink()
    os.symlink(target, folder / "01.jpg")
    assert "symlink" in refusal(folder) or "regular" in refusal(folder)


def test_folder_must_be_inside_the_outbox_when_one_is_set(tmp_path):
    outbox = tmp_path / "outbox"
    outbox.mkdir()
    inside = make_package(outbox)
    assert load_package(inside, outbox=outbox)
    outside = make_package(tmp_path / "other")
    assert "outbox" in refusal(outside, outbox=outbox)
    sneaky = outbox / ".." / "other" / outside.name
    assert "outbox" in refusal(sneaky, outbox=outbox)
