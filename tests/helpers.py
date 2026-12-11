"""Synthetic fixtures and fakes for the ready_to_post tests. Nothing here touches a real Immich or Telegram."""
from __future__ import annotations

import hashlib
import json
import os
import random
import struct
import uuid
from pathlib import Path

FAKE_KEY = "fake-immich-key-0123456789abcdef-NOT-REAL"


def jpeg(seed: int, width: int = 1080, height: int = 1350, exif: bool = False) -> bytes:
    """A syntactically valid, unique, tiny JPEG shell (SOI, SOF0 with the size, SOS, noise, EOI)."""
    rng = random.Random(seed)
    out = b"\xff\xd8"
    if exif:
        body = b"Exif\x00\x00" + bytes(rng.randrange(256) for _ in range(8))
        out += b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body
    out += b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    out += b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
    out += bytes(rng.randrange(256) for _ in range(64)) + b"\xff\xd9"
    return out


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def make_package(root: Path, n: int = 2, *, slug: str = "sample-post", pkg: str = "1a2b3c4d", revision: int = 3,
                 caption: str = "Indian roller at first light.\n\n#indianroller #wildlife #birdphotography",
                 post_id: str = "post-0001", exif: bool = False, alt_len: int = 0,
                 **record_overrides) -> Path:
    """Write a package folder in the ready-to-post/1 layout (as any package writer would)."""
    folder = root / f"{slug}-{pkg}"
    folder.mkdir(parents=True)
    images = []
    for i in range(1, n + 1):
        name = f"{i:02d}.jpg"
        data = jpeg(seed=i * 7919 + revision, exif=exif)
        (folder / name).write_bytes(data)
        images.append({"position": i, "name": name, "sha256": sha256(data), "bytes": len(data), "width": 1080,
                       "height": 1350, "alt_text": f"A bird, frame {i}." + (" word" * alt_len)})
    (folder / "caption.txt").write_text(caption + "\n")
    (folder / "alt-text.txt").write_text("".join(f"{i['name']}: {i['alt_text']}\n" for i in images))
    record = {"schema": "ready-to-post/1", "post_id": post_id, "revision": revision, "caption": caption,
              "images": images, "published": False}
    record.update(record_overrides)
    (folder / "package.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
    for p in [folder, *folder.iterdir()]:
        os.chmod(p, 0o750 if p.is_dir() else 0o640)
    return folder


def rewrite_record(folder: Path, **changes) -> None:
    path = folder / "package.json"
    record = json.loads(path.read_text())
    record.update(changes)
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False))


class FakeImmich:
    """An in-memory Immich v3.4.2 reduced to the five calls the plugin may make. It is the `transport`
    the client is given: transport(method, url, headers, body, timeout) -> (status, bytes)."""

    def __init__(self, key: str = FAKE_KEY):
        self.key = key
        self.assets: dict[str, dict] = {}        # sha1 -> {id, trashed}
        self.albums: dict[str, dict] = {}        # id -> {albumName, assets:set, createdAt}
        self.calls: list[tuple[str, str]] = []
        self.fail_uploads_for: set[str] = set()  # filenames whose upload answers 500
        self.fail_all = False
        self.echo_key_in_errors = False
        self.seen_headers: list[dict] = []

    # -- helpers
    def add_asset(self, data: bytes, trashed: bool = False) -> str:
        aid = str(uuid.uuid4())
        self.assets[sha1(data)] = {"id": aid, "trashed": trashed}
        return aid

    def add_album(self, name: str, created: str = "2026-01-01T00:00:00Z") -> str:
        aid = str(uuid.uuid4())
        self.albums[aid] = {"albumName": name, "assets": set(), "createdAt": created}
        return aid

    def count(self, method: str, path: str) -> int:
        return sum(1 for c in self.calls if c == (method, path))

    @staticmethod
    def _json(status: int, obj) -> tuple[int, bytes]:
        return status, json.dumps(obj).encode()

    # -- the transport
    def __call__(self, method, url, headers, body, timeout):
        from urllib.parse import parse_qs, urlsplit
        parts = urlsplit(url)
        path = parts.path
        self.calls.append((method, path))
        self.seen_headers.append(dict(headers))
        hdr = {k.lower(): v for k, v in headers.items()}
        if self.fail_all:
            return self._json(500, {"message": f"boom, key was {hdr.get('x-api-key')}" if self.echo_key_in_errors
                                    else "boom"})
        if hdr.get("x-api-key") != self.key:
            return self._json(401, {"message": "Invalid API key"})
        if (method, path) == ("POST", "/api/assets/bulk-upload-check"):
            results = []
            for item in json.loads(body)["assets"]:
                hit = self.assets.get(item["checksum"].lower())
                if hit:
                    results.append({"id": item["id"], "action": "reject", "reason": "duplicate",
                                    "assetId": hit["id"], "isTrashed": hit["trashed"]})
                else:
                    results.append({"id": item["id"], "action": "accept"})
            return self._json(200, {"results": results})
        if (method, path) == ("POST", "/api/assets"):
            fields = _parse_multipart(headers, body)
            data = fields["assetData"][1]
            filename = fields["assetData"][0]
            if filename in self.fail_uploads_for:
                return self._json(500, {"message": f"upload of {filename} failed"
                                        + (f" with key {hdr.get('x-api-key')}" if self.echo_key_in_errors else "")})
            digest = sha1(data)
            if hdr.get("x-immich-checksum") not in (None, digest):
                return self._json(400, {"message": "checksum mismatch"})
            if digest in self.assets:
                return self._json(200, {"id": self.assets[digest]["id"], "status": "duplicate"})
            return self._json(201, {"id": self.add_asset(data), "status": "created"})
        if (method, path) == ("GET", "/api/albums"):
            # deliberately ignores ?name=: the client must filter for the exact name itself
            return self._json(200, [{"id": i, "albumName": a["albumName"], "createdAt": a["createdAt"]}
                                    for i, a in self.albums.items()])
        if (method, path) == ("POST", "/api/albums"):
            album = json.loads(body)
            return self._json(201, {"id": self.add_album(album["albumName"]), "albumName": album["albumName"]})
        if method == "PUT" and path.startswith("/api/albums/") and path.endswith("/assets"):
            album = self.albums.get(path.split("/")[3])
            if album is None:
                return self._json(404, {"message": "Not found"})
            out = []
            for aid in json.loads(body)["ids"]:
                if aid in album["assets"]:
                    out.append({"id": aid, "success": False, "error": "duplicate"})
                else:
                    album["assets"].add(aid)
                    out.append({"id": aid, "success": True})
            return self._json(200, out)
        return self._json(404, {"message": f"unexpected {method} {path}"})


def _parse_multipart(headers, body: bytes) -> dict[str, tuple[str | None, bytes]]:
    ctype = {k.lower(): v for k, v in headers.items()}["content-type"]
    boundary = ctype.split("boundary=")[1].encode()
    fields = {}
    for part in body.split(b"--" + boundary)[1:]:
        if part.startswith(b"--"):
            break
        head, _, content = part.partition(b"\r\n\r\n")
        content = content[:-2] if content.endswith(b"\r\n") else content
        disp = head.decode(errors="replace")
        name = disp.split('name="')[1].split('"')[0]
        filename = disp.split('filename="')[1].split('"')[0] if 'filename="' in disp else None
        fields[name] = (filename, content)
    return fields


class FakeRunner:
    """Stands in for subprocess.run of `hermes send`; records every message, can fail chosen ones."""

    def __init__(self):
        self.sent: list[dict] = []
        self.fail_when = lambda text: False

    def __call__(self, argv, **kw):
        import subprocess
        text = argv[-1]
        if self.fail_when(text):
            return subprocess.CompletedProcess(argv, 1, "", "delivery failed")
        self.sent.append({"argv": list(argv), "text": text})
        return subprocess.CompletedProcess(argv, 0, "ok", "")
