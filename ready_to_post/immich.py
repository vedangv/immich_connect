"""A narrow Immich v3.4.2 client: exactly the five calls Ready to Post needs, nothing else.

Spec (open-api/immich-openapi-specs.json at tag v3.4.2) and the API-key permission each call needs:

    POST /assets/bulk-upload-check   asset.upload      {assets:[{id, checksum(sha1)}]} -> results[{id, action, reason, assetId, isTrashed}]
    POST /assets                     asset.upload      multipart assetData, fileCreatedAt, fileModifiedAt; header x-immich-checksum (sha1)
                                                       -> 201 {id,status:created} | 200 {id,status:duplicate}
    GET  /albums?name=<exact>        album.read        -> [AlbumResponseDto]
    POST /albums                     album.create      {albumName}
    PUT  /albums/{id}/assets         albumAsset.create {ids} -> [{id, success, error: duplicate|no_permission|not_found|unknown|validation}]

There is no delete, no asset read, no download and no album update here. The key travels only in the x-api-key
header; it is never put in a URL, a log line or an exception.
"""
from __future__ import annotations

import json
import logging
import os
import stat
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Callable

log = logging.getLogger(__name__)

PERMISSIONS = ("asset.upload", "album.create", "album.read", "albumAsset.create")
Transport = Callable[[str, str, dict, "bytes | None", float], "tuple[int, bytes]"]


class ImmichError(Exception):
    """A failed Immich call. The message never contains the API key."""


def read_secret_file(path, label: str = "the Immich key file", error=None) -> str:
    """A secret from a regular, non-symlink file whose mode leaves it to its owner (600 or tighter)."""
    error = error or ImmichError
    try:
        info = os.lstat(path)
    except (OSError, TypeError, ValueError):
        raise error(f"{label} cannot be read") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise error(f"{label} is not a regular file")
    if stat.S_IMODE(info.st_mode) & 0o177:
        raise error(f"{label} must be mode 600 (it is {stat.S_IMODE(info.st_mode):o})")
    if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
        raise error(f"{label} is not owned by the user running this connector")
    try:
        with open(path, encoding="utf-8") as fh:
            secret = fh.read().strip()
    except (OSError, UnicodeDecodeError):
        raise error(f"{label} cannot be read") from None
    if not secret:
        raise error(f"{label} is empty")
    return secret


def read_key_file(path) -> str:
    """The Immich API key from its mode-600 file."""
    return read_secret_file(path, "the Immich key file", ImmichError)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):          # never carry the key to another address
        return None


def _urllib_transport(method: str, url: str, headers: dict, body, timeout: float):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _multipart(fields: dict[str, str], filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = []
    for name, value in fields.items():
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    out.append((f'--{boundary}\r\nContent-Disposition: form-data; name="assetData"; filename="{filename}"\r\n'
                'Content-Type: image/jpeg\r\n\r\n').encode() + data + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


class ImmichClient:
    def __init__(self, base_url: str, api_key: str, *, transport: Transport | None = None, timeout: float = 60.0):
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            raise ImmichError("the Immich URL must be http(s)://host[:port]/api with no credentials in it")
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._transport = transport or _urllib_transport
        self._timeout = timeout

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, "[key]") if self._key else text

    def _call(self, method: str, path: str, *, query: dict | None = None, json_body=None, raw: bytes | None = None,
              headers: dict | None = None):
        url = self._base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        head = {"x-api-key": self._key, "Accept": "application/json", **(headers or {})}
        body = raw
        if json_body is not None:
            body, head["Content-Type"] = json.dumps(json_body).encode(), "application/json"
        label = f"{method} {path}"
        try:
            status, content = self._transport(method, url, head, body, self._timeout)
        except Exception as exc:                         # network errors can quote the request: scrub them
            raise ImmichError(f"Immich {label} failed ({type(exc).__name__})") from None
        if status >= 300:
            log.warning("Immich %s answered %s", label, status)
            raise ImmichError(f"Immich {label} answered {status}")
        try:
            return status, (json.loads(content) if content else None)
        except ValueError:
            raise ImmichError(f"Immich {label} answered something that is not JSON") from None

    # ---- asset.upload ----
    def bulk_check(self, checksums: dict[str, str]) -> dict[str, dict]:
        """``{name: sha1}`` -> ``{name: {duplicate, asset_id?, trashed?}}`` using POST /assets/bulk-upload-check."""
        _, found = self._call("POST", "/assets/bulk-upload-check",
                              json_body={"assets": [{"id": n, "checksum": c} for n, c in checksums.items()]})
        out = {}
        for item in (found or {}).get("results", []):
            if item.get("action") == "reject" and item.get("reason") == "duplicate" and item.get("assetId"):
                out[item["id"]] = {"duplicate": True, "asset_id": item["assetId"],
                                   "trashed": bool(item.get("isTrashed"))}
            elif item.get("action") == "accept":
                out[item["id"]] = {"duplicate": False}
            else:
                raise ImmichError(f"Immich refused {item.get('id')} ({item.get('reason') or 'unsupported'})")
        for name in checksums:
            out.setdefault(name, {"duplicate": False})
        return out

    def upload(self, filename: str, data: bytes, sha1: str, *, modified: datetime | None = None) -> dict:
        when = (modified or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        body, ctype = _multipart({"fileCreatedAt": when, "fileModifiedAt": when}, filename, data)
        status, found = self._call("POST", "/assets", raw=body,
                                   headers={"Content-Type": ctype, "x-immich-checksum": sha1})
        if not isinstance(found, dict) or not found.get("id") or found.get("status") not in ("created", "duplicate"):
            raise ImmichError("Immich POST /assets answered an unexpected body")
        return {"id": found["id"], "status": found["status"]}

    # ---- album.read / album.create / albumAsset.create ----
    def find_album(self, name: str) -> str | None:
        """The id of the oldest album named exactly ``name`` (GET /albums?name= is an exact match), or None."""
        _, found = self._call("GET", "/albums", query={"name": name})
        hits = [a for a in (found or []) if a.get("albumName") == name and a.get("id")]
        hits.sort(key=lambda a: str(a.get("createdAt") or ""))
        return hits[0]["id"] if hits else None

    def create_album(self, name: str) -> str:
        _, found = self._call("POST", "/albums", json_body={"albumName": name})
        if not isinstance(found, dict) or not found.get("id"):
            raise ImmichError("Immich POST /albums answered an unexpected body")
        return found["id"]

    def add_to_album(self, album_id: str, asset_ids: list[str]) -> dict[str, str]:
        """``{asset_id: 'added' | 'already'}``; any other per-asset error raises."""
        if not asset_ids:
            return {}
        _, found = self._call("PUT", f"/albums/{urllib.parse.quote(album_id, safe='')}/assets",
                              json_body={"ids": asset_ids})
        out = {}
        for item in found or []:
            if item.get("success"):
                out[item["id"]] = "added"
            elif item.get("error") == "duplicate":
                out[item["id"]] = "already"
            else:
                raise ImmichError(f"Immich would not add {item.get('id')} to the album ({item.get('error')})")
        missing = [a for a in asset_ids if a not in out]
        if missing:
            raise ImmichError("Immich did not answer for every asset added to the album")
        return out
