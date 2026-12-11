"""Write a Ready to Post package from JPEGs you already have.

Each image is copied, never moved or changed in place. EXIF, XMP, Photoshop and comment segments are removed, so
camera, GPS and editing data never leave. With Pillow installed and ``resize_to`` set, large images are turned
upright and scaled down; without Pillow, images must already be no larger than ``max_edge`` and upright.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import struct
import tempfile
from datetime import datetime
from pathlib import Path

from .package import IMAGE_NAME, SCHEMA, _jpeg_facts, load_package

MAX_IMAGES = 20               # Instagram's carousel limit
MAX_CAPTION = 2200            # Instagram's caption limit
POST_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
_DROP_APP1 = (b"Exif\x00", b"http://ns.adobe.com/xap", b"http://ns.adobe.com/xmp")


class BuildRefused(Exception):
    """The images or text cannot make a package. ``str(exc)`` says why."""


def strip_metadata(data: bytes) -> bytes:
    """The JPEG without EXIF/XMP (APP1), Photoshop (APP13) and comment segments. The image data is unchanged."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    out, pos, n = [b"\xff\xd8"], 2, len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            raise ValueError("broken JPEG markers")
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            out.append(data[pos:pos + 2])
            pos += 2
            continue
        if marker == 0xD9:
            break
        (length,) = struct.unpack(">H", data[pos + 2:pos + 4])
        segment = data[pos:pos + 2 + length]
        body = segment[4:]
        drop = (marker == 0xE1 and body.startswith(_DROP_APP1)) or (marker == 0xED) or (marker == 0xFE)
        if marker == 0xDA:                       # start of scan: everything after it is image data
            out.append(data[pos:])
            return b"".join(out)
        if not drop:
            out.append(segment)
        pos += 2 + length
    out.append(data[pos:])
    return b"".join(out)


def exif_orientation(data: bytes) -> int:
    """The EXIF orientation (1 = upright), or 1 when there is none or it cannot be read."""
    pos, n = 2, len(data)
    while pos + 4 <= n and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker == 0xDA or marker == 0xD9:
            break
        (length,) = struct.unpack(">H", data[pos + 2:pos + 4])
        body = data[pos + 4:pos + 2 + length]
        if marker == 0xE1 and body.startswith(b"Exif\x00\x00"):
            tiff = body[6:]
            try:
                endian = {b"II": "<", b"MM": ">"}[tiff[:2]]
                (ifd,) = struct.unpack(endian + "I", tiff[4:8])
                (count,) = struct.unpack(endian + "H", tiff[ifd:ifd + 2])
                for i in range(count):
                    entry = tiff[ifd + 2 + 12 * i: ifd + 14 + 12 * i]
                    tag, _type, _count = struct.unpack(endian + "HHI", entry[:8])
                    if tag == 0x0112:
                        return struct.unpack(endian + "H", entry[8:10])[0]
            except (KeyError, struct.error, IndexError):
                return 1
            return 1
        pos += 2 + length
    return 1


def _pillow():
    try:
        from PIL import Image, ImageOps          # optional: pip install Pillow
        return Image, ImageOps
    except ImportError:
        return None


def prepare_image(data: bytes, *, max_edge: int, resize_to: int, name: str) -> bytes:
    """Package-ready JPEG bytes from a source JPEG, or BuildRefused."""
    try:
        width, height, _ = _jpeg_facts(data)
    except (ValueError, struct.error):
        raise BuildRefused(f"{name} is not a JPEG") from None
    orientation = exif_orientation(data)
    wants_work = orientation != 1 or max(width, height) > max_edge or (resize_to and width > resize_to)
    if wants_work and resize_to:
        pil = _pillow()
        if pil is not None:
            Image, ImageOps = pil
            with Image.open(io.BytesIO(data)) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                if im.width > resize_to:
                    im = im.resize((resize_to, max(1, round(im.height * resize_to / im.width))), Image.LANCZOS)
                if max(im.size) > max_edge:
                    scale = max_edge / max(im.size)
                    im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=92, optimize=True)     # no exif= argument: no metadata is written
                return strip_metadata(buf.getvalue())
    if orientation != 1:
        raise BuildRefused(f"{name} is stored rotated (EXIF orientation {orientation}); export it upright, "
                           "or install Pillow so it can be turned for you")
    if max(width, height) > max_edge:
        raise BuildRefused(f"{name} is {width} x {height}, larger than {max_edge} px; export it smaller, "
                           "or install Pillow so it can be resized for you")
    try:
        return strip_metadata(data)
    except (ValueError, struct.error):
        raise BuildRefused(f"{name} is not a JPEG") from None


def _one_line(text: str) -> str:
    return " ".join(str(text or "").split())


def build_package(sources: list[Path], caption: str, alt_text: list[str] | None, *, outbox: str | Path,
                  post_id: str | None = None, max_edge: int = 2160, resize_to: int = 1080,
                  now: datetime | None = None) -> dict:
    """Write ``<outbox>/<post_id>-r<revision>/`` and return what was written. The sources are only read."""
    outbox = Path(outbox)
    if not outbox.is_dir():
        raise BuildRefused("the outbox folder does not exist")
    if not sources:
        raise BuildRefused("give at least one image")
    if len(sources) > MAX_IMAGES:
        raise BuildRefused(f"a post holds at most {MAX_IMAGES} images")
    if not isinstance(caption, str):
        raise BuildRefused("the caption must be text")
    caption = caption.strip().replace("\r\n", "\n")
    if len(caption) > MAX_CAPTION:
        raise BuildRefused(f"the caption is longer than Instagram's {MAX_CAPTION} characters")
    alts = list(alt_text or [])
    if alts and len(alts) != len(sources):
        raise BuildRefused("give one alt text per image, or none")
    alts = [_one_line(a) for a in alts] or [""] * len(sources)
    post_id = (post_id or (now or datetime.now()).strftime("post-%Y%m%d-%H%M%S")).strip().lower()
    if not POST_ID.fullmatch(post_id):
        raise BuildRefused("post_id may hold only a-z, 0-9 and -, up to 60 characters")

    images, payloads = [], []
    for position, (src, alt) in enumerate(zip(sources, alts), start=1):
        src = Path(src)
        if src.is_symlink() or not src.is_file():
            raise BuildRefused(f"{src.name} is not a regular file")
        name = f"{position:02d}.jpg"
        assert IMAGE_NAME.fullmatch(name)
        data = prepare_image(src.read_bytes(), max_edge=max_edge, resize_to=resize_to, name=src.name)
        width, height, meta = _jpeg_facts(data)
        if meta:
            raise BuildRefused(f"{src.name} still carries metadata after cleaning")
        payloads.append((name, data))
        images.append({"position": position, "name": name, "sha256": hashlib.sha256(data).hexdigest(),
                       "bytes": len(data), "width": width, "height": height, "alt_text": alt})

    taken = [int(m.group(1)) for d in outbox.iterdir()
             if (m := re.fullmatch(re.escape(post_id) + r"-r(\d+)", d.name))]
    revision = max(taken, default=0) + 1
    record = {"schema": SCHEMA, "post_id": post_id, "revision": revision, "caption": caption,
              "images": images, "published": False}
    final = outbox / f"{post_id}-r{revision}"
    if final.exists():
        raise BuildRefused("another package for this post was written at the same moment; try again")
    tmp = Path(tempfile.mkdtemp(prefix=".building-", dir=outbox))
    try:
        for name, data in payloads:
            (tmp / name).write_bytes(data)
        (tmp / "caption.txt").write_text(caption + "\n", encoding="utf-8")
        (tmp / "alt-text.txt").write_text("".join(f"{i['name']}: {i['alt_text']}\n" for i in images), encoding="utf-8")
        (tmp / "package.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        os.rename(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    load_package(final, outbox=outbox, max_edge=max_edge)      # what was written must pass the same checks
    return {"package_dir": str(final), "post_id": post_id, "revision": revision,
            "images": [{"name": i["name"], "width": i["width"], "height": i["height"], "bytes": i["bytes"]}
                       for i in images]}
