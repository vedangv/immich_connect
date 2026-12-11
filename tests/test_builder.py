"""prepare_post / list_post_images: building a package from JPEGs, without Pillow."""
import json
import struct

import pytest

from helpers import jpeg
from ready_to_post import builder
from ready_to_post.builder import BuildRefused, build_package, exif_orientation, strip_metadata
from ready_to_post.package import load_package
from ready_to_post.service import Config, list_images, prepare


def with_segments(data: bytes, *segments: tuple[int, bytes]) -> bytes:
    """Insert APPn/COM segments right after SOI."""
    extra = b"".join(bytes([0xFF, m]) + struct.pack(">H", len(body) + 2) + body for m, body in segments)
    return data[:2] + extra + data[2:]


def orientation_app1(value: int) -> tuple[int, bytes]:
    tiff = b"MM\x00\x2a" + struct.pack(">I", 8) + struct.pack(">H", 1)
    tiff += struct.pack(">HHIHH", 0x0112, 3, 1, value, 0) + struct.pack(">I", 0)
    return 0xE1, b"Exif\x00\x00" + tiff


@pytest.fixture(autouse=True)
def no_pillow(monkeypatch):
    monkeypatch.setattr(builder, "_pillow", lambda: None)


@pytest.fixture
def dirs(tmp_path):
    src, outbox = tmp_path / "photos", tmp_path / "outbox"
    (src / "trip").mkdir(parents=True)
    outbox.mkdir()
    return src, outbox


def test_strip_metadata_drops_exif_xmp_photoshop_and_comments_and_keeps_the_image():
    plain = jpeg(1)
    dirty = with_segments(plain, orientation_app1(1), (0xE1, b"http://ns.adobe.com/xap/1.0/\x00<x/>"),
                          (0xED, b"Photoshop 3.0\x00gps"), (0xFE, b"shot by someone"), (0xE0, b"JFIF\x00\x01\x02"))
    clean = strip_metadata(dirty)
    assert b"Exif" not in clean and b"adobe" not in clean and b"Photoshop" not in clean and b"shot by" not in clean
    assert b"JFIF" in clean                       # APP0 is not metadata
    assert clean.endswith(plain[plain.index(b"\xff\xda"):])
    with pytest.raises(ValueError):
        strip_metadata(b"not a jpeg")


def test_exif_orientation_reads_the_tag_and_defaults_to_upright():
    assert exif_orientation(jpeg(1)) == 1
    assert exif_orientation(with_segments(jpeg(1), orientation_app1(6))) == 6
    assert exif_orientation(with_segments(jpeg(1), (0xE1, b"Exif\x00\x00garbage"))) == 1


def test_build_writes_a_clean_package_that_loads(dirs):
    src, outbox = dirs
    (src / "a.jpg").write_bytes(with_segments(jpeg(1), orientation_app1(1)))
    (src / "b.jpg").write_bytes(jpeg(2))
    out = build_package([src / "a.jpg", src / "b.jpg"], "  A caption\r\n#tag ", ["first\nimage", "second"],
                        outbox=outbox, post_id="Trip-1")
    assert out["post_id"] == "trip-1" and out["revision"] == 1
    folder = outbox / "trip-1-r1"
    assert out["package_dir"] == str(folder)
    assert b"Exif" not in (folder / "01.jpg").read_bytes()
    record = json.loads((folder / "package.json").read_text())
    assert record["caption"] == "A caption\n#tag" and record["images"][0]["alt_text"] == "first image"
    pkg = load_package(folder, outbox=outbox, expect_post_id="trip-1", expect_revision=1)
    assert pkg.hashtags == ["#tag"]
    assert (src / "a.jpg").read_bytes().count(b"Exif") == 1     # the source is never changed
    assert not [p for p in outbox.iterdir() if p.name.startswith(".building-")]


def test_revisions_count_up_per_post_id(dirs):
    src, outbox = dirs
    (src / "a.jpg").write_bytes(jpeg(1))
    revs = [build_package([src / "a.jpg"], "c", None, outbox=outbox, post_id="p")["revision"] for _ in range(3)]
    assert revs == [1, 2, 3]
    assert build_package([src / "a.jpg"], "c", None, outbox=outbox, post_id="q")["revision"] == 1


@pytest.mark.parametrize("kwargs, words", [
    (dict(alt_text=["one", "two"]), "one alt text per image"),
    (dict(post_id="../evil"), "post_id"),
    (dict(post_id="x" * 61), "post_id"),
    (dict(caption="c" * 2201), "2200"),
])
def test_bad_inputs_are_refused(dirs, kwargs, words):
    src, outbox = dirs
    (src / "a.jpg").write_bytes(jpeg(1))
    args = {"caption": "c", "alt_text": None, **kwargs}
    with pytest.raises(BuildRefused, match=words):
        build_package([src / "a.jpg"], args.pop("caption"), args.pop("alt_text"), outbox=outbox, **args)
    assert list(outbox.iterdir()) == []


def test_without_pillow_rotated_or_oversized_images_are_refused(dirs):
    src, outbox = dirs
    (src / "rot.jpg").write_bytes(with_segments(jpeg(1), orientation_app1(6)))
    (src / "big.jpg").write_bytes(jpeg(2, width=4000, height=3000))
    (src / "fake.jpg").write_bytes(b"hello")
    for name, words in (("rot.jpg", "rotated"), ("big.jpg", "larger than"), ("fake.jpg", "not a JPEG")):
        with pytest.raises(BuildRefused, match=words):
            build_package([src / name], "c", None, outbox=outbox, post_id="p")
    with pytest.raises(BuildRefused, match="at most 20"):
        build_package([src / "rot.jpg"] * 21, "c", None, outbox=outbox)


def test_symlinked_sources_are_refused(dirs, tmp_path):
    src, outbox = dirs
    secret = tmp_path / "elsewhere.jpg"
    secret.write_bytes(jpeg(3))
    (src / "link.jpg").symlink_to(secret)
    with pytest.raises(BuildRefused, match="regular file"):
        build_package([src / "link.jpg"], "c", None, outbox=outbox)


def cfg_for(src, outbox) -> Config:
    return Config(outbox_dir=str(outbox), source_dir=str(src))


def test_list_images_shows_folders_and_jpegs_and_stays_inside_source_dir(dirs, tmp_path):
    src, outbox = dirs
    (src / "a.jpg").write_bytes(jpeg(1))
    (src / "notes.txt").write_text("x")
    (src / ".hidden.jpg").write_bytes(jpeg(2))
    (src / "trip" / "b.JPEG").write_bytes(jpeg(3))
    top = list_images(cfg_for(src, outbox))
    assert top["status"] == "ok" and top["folders"] == ["trip"] and [i["path"] for i in top["images"]] == ["a.jpg"]
    assert [i["path"] for i in list_images(cfg_for(src, outbox), "trip")["images"]] == ["trip/b.JPEG"]
    for escape in ("..", "../..", "/etc", "trip/../../"):
        assert list_images(cfg_for(src, outbox), escape)["status"] == "error"
    assert list_images(Config(outbox_dir=str(outbox)))["status"] == "error"     # no source_dir set


def test_prepare_builds_from_source_dir_and_refuses_paths_outside_it(dirs, tmp_path):
    src, outbox = dirs
    (src / "trip" / "b.jpg").write_bytes(jpeg(3))
    (tmp_path / "outside.jpg").write_bytes(jpeg(4))
    out = prepare(cfg_for(src, outbox), ["trip/b.jpg"], "Caption", ["alt"], "trip")
    assert out["status"] == "prepared" and out["revision"] == 1 and "ready_to_post" in out["next"]
    for bad in (["../outside.jpg"], [str(tmp_path / "outside.jpg")], "trip/b.jpg", [1]):
        res = prepare(cfg_for(src, outbox), bad, "Caption")
        assert res["status"] == "refused", (bad, res)
    assert sorted(p.name for p in outbox.iterdir()) == ["trip-r1"]


def real_jpeg(width, height, orientation=None) -> bytes:
    Image = pytest.importorskip("PIL.Image")
    import io
    im = Image.new("RGB", (width, height), (200, 100, 50))
    buf = io.BytesIO()
    if orientation:
        exif = Image.Exif()
        exif[0x0112] = orientation
        im.save(buf, "JPEG", exif=exif.tobytes())
    else:
        im.save(buf, "JPEG")
    return buf.getvalue()


def test_with_pillow_images_are_turned_upright_and_resized(dirs, monkeypatch):
    pytest.importorskip("PIL")
    monkeypatch.undo()                                  # use the real Pillow
    src, outbox = dirs
    (src / "rot.jpg").write_bytes(real_jpeg(3000, 2000, orientation=6))   # stored landscape, shown portrait
    out = build_package([src / "rot.jpg"], "c", None, outbox=outbox, post_id="p", resize_to=1080)
    img = out["images"][0]
    assert (img["width"], img["height"]) == (1080, 1620)
    assert b"Exif" not in (outbox / "p-r1" / "01.jpg").read_bytes()
