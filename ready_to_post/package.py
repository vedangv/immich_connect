"""Load and verify a Ready to Post package folder.

A package is one Instagram post, ready to hand over. Any tool can write one (``ready_to_post.builder`` does):

    <post-id>-r<revision>/01.jpg .. NN.jpg  caption.txt  alt-text.txt  package.json

package.json (schema ``ready-to-post/1``) carries post_id, revision, caption, images[{position, name, sha256, bytes,
width, height, alt_text}] and published=false. Nothing here is lenient: any doubt refuses, and nothing is uploaded.
"""
from __future__ import annotations

import hashlib
import json
import re
import stat
import struct
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = "ready-to-post/1"
IMAGE_NAME = re.compile(r"(0[1-9]|1[0-9]|20)\.jpg")        # up to 20 images, the Instagram carousel limit
HASHTAG = re.compile(r"#\w+", re.UNICODE)
MAX_FILE_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_EDGE = 2160                                    # the package is 1080 px wide; anything near an original is refused


class PackageRefused(Exception):
    """The package is not safe to upload. ``str(exc)`` lists every problem found."""

    def __init__(self, problems: list[str] | str):
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class Image:
    name: str
    path: Path
    sha256: str
    sha1: str
    size: int
    width: int
    height: int
    alt_text: str


@dataclass(frozen=True)
class Package:
    folder: Path
    post_id: str
    revision: int
    caption: str
    images: list[Image]
    package_key: str                       # sha256 of package.json's bytes: names this exact package
    hashtags: list[str] = field(default_factory=list)

    @property
    def alt_text(self) -> list[str]:
        return [i.alt_text for i in self.images]


def _jpeg_facts(data: bytes) -> tuple[int, int, bool]:
    """(width, height, has_exif_or_xmp) from the JPEG's markers; raises ValueError when it is not a JPEG."""
    if data[:3] != b"\xff\xd8\xff":
        raise ValueError("not a JPEG")
    pos, n, size, meta = 2, len(data), None, False
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            raise ValueError("broken JPEG markers")
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if marker == 0xD9:
            break
        (length,) = struct.unpack(">H", data[pos + 2:pos + 4])
        body = data[pos + 4:pos + 2 + length]
        if marker == 0xE1 and (body.startswith(b"Exif\x00") or body.startswith(b"http://ns.adobe.com/xap")):
            meta = True
        if marker == 0xED and body.startswith(b"Photoshop"):
            meta = True
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC) and len(body) >= 5:
            _, height, width = struct.unpack(">BHH", body[:5])
            size = (width, height)
        if marker == 0xDA:
            break
        pos += 2 + length
    if size is None:
        raise ValueError("no frame header")
    return size[0], size[1], meta


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load_package(folder, *, outbox=None, expect_post_id: str | None = None, expect_revision: int | None = None,
                 max_edge: int = DEFAULT_MAX_EDGE) -> Package:
    """Read ``folder`` and return the verified Package, or raise PackageRefused with every problem."""
    path = Path(folder)
    problems: list[str] = []
    if path.is_symlink() or not path.is_dir():
        raise PackageRefused(f"{path.name or path} is not a folder")
    if outbox is not None:
        try:
            inside = path.resolve().is_relative_to(Path(outbox).resolve()) and path.resolve() != Path(outbox).resolve()
        except OSError:
            inside = False
        if not inside:
            raise PackageRefused("the folder is not inside the outbox")

    files: dict[str, bytes] = {}
    for entry in sorted(path.iterdir()):
        try:
            mode = entry.lstat().st_mode
        except OSError:
            problems.append(f"{entry.name} cannot be read")
            continue
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            problems.append(f"{entry.name} is a symlink or not a regular file")
        elif entry.stat().st_size > MAX_FILE_BYTES:
            problems.append(f"{entry.name} is too large")
        else:
            files[entry.name] = entry.read_bytes()
    if problems:
        raise PackageRefused(problems)

    if "package.json" not in files:
        raise PackageRefused("package.json is missing: this is not a Ready to Post package")
    try:
        record = json.loads(files["package.json"])
    except ValueError:
        raise PackageRefused("package.json is not valid JSON") from None
    if not isinstance(record, dict):
        raise PackageRefused("package.json is not an object")

    if record.get("schema") != SCHEMA:
        problems.append(f"package.json schema is not {SCHEMA}")
    post_id = record.get("post_id")
    if not isinstance(post_id, str) or not post_id.strip():
        problems.append("package.json has no post_id")
    revision = record.get("revision")
    if not _is_int(revision) or revision < 1:
        problems.append("package.json has no revision (a whole number from 1)")
    if record.get("published") is not False:
        problems.append("package.json says published is not false: it is not a fresh package")
    if expect_post_id is not None and post_id != expect_post_id:
        problems.append(f"the package is for post {post_id!r}, not {expect_post_id!r}")
    if expect_revision is not None and revision != expect_revision:
        problems.append(f"the package is revision {revision}, not revision {expect_revision}")
    caption = record.get("caption")
    if not isinstance(caption, str):
        problems.append("package.json has no caption")

    entries = record.get("images")
    if not isinstance(entries, list) or not entries or not all(isinstance(e, dict) for e in entries):
        problems.append("package.json lists no images")
        raise PackageRefused(problems)
    names = [str(e.get("name")) for e in entries]
    for name in names:
        if not IMAGE_NAME.fullmatch(name):
            problems.append(f"{name} is not a package image name")
    if len(set(names)) != len(names):
        problems.append("package.json lists an image twice")
    if names != sorted(names) or [e.get("position") for e in entries] != list(range(1, len(entries) + 1)):
        problems.append("package.json images are not in posting order 1..N")

    wanted = {*names, "caption.txt", "alt-text.txt", "package.json"}
    missing, extra = sorted(wanted - set(files)), sorted(set(files) - wanted)
    if missing:
        problems.append("missing " + ", ".join(missing))
    if extra:
        problems.append("unexpected " + ", ".join(extra))

    images: list[Image] = []
    for e in entries:
        name = str(e.get("name"))
        data = files.get(name)
        if data is None or not IMAGE_NAME.fullmatch(name):
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest != e.get("sha256"):
            problems.append(f"{name} does not match the package's SHA-256")
            continue
        if e.get("bytes") != len(data):
            problems.append(f"{name} is not the recorded size")
        try:
            width, height, meta = _jpeg_facts(data)
        except (ValueError, struct.error):
            problems.append(f"{name} is not a JPEG")
            continue
        if meta:
            problems.append(f"{name} carries metadata (EXIF/XMP); the package images must have none")
        if max(width, height) > max_edge:
            problems.append(f"{name} is too large ({width} x {height}); only resized package images may leave")
        if (e.get("width"), e.get("height")) != (width, height):
            problems.append(f"{name} is not the recorded size in pixels")
        alt = e.get("alt_text")
        images.append(Image(name, path / name, digest, hashlib.sha1(data).hexdigest(), len(data), width, height,
                            alt if isinstance(alt, str) else ""))

    if isinstance(caption, str) and "caption.txt" in files and files["caption.txt"] != (caption + "\n").encode():
        problems.append("caption.txt does not match package.json's caption")
    if "alt-text.txt" in files:
        want = "".join(f"{e.get('name')}: {e.get('alt_text') or ''}\n" for e in entries).encode()
        if files["alt-text.txt"] != want:
            problems.append("alt-text.txt does not match package.json's alt text")
    if problems:
        raise PackageRefused(problems)

    return Package(folder=path, post_id=post_id, revision=revision,
                   caption=caption, images=images, package_key=hashlib.sha256(files["package.json"]).hexdigest(),
                   hashtags=HASHTAG.findall(caption))
