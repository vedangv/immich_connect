"""The Ready to Post run: verify the package, upload to Immich, file it in the album, hand it to the owner.

Also ``prepare`` (write a package from JPEGs in ``source_dir``) and ``list_images`` (what ``source_dir`` holds).

Order and guarantees:
  1. load_package refuses anything incomplete, changed, extra or without an approved revision. Nothing else runs.
  2. bulk-upload-check by SHA-1 de-duplicates; only unknown images are uploaded. A duplicate that sits in Immich's
     trash is reported, never restored (the key has no asset.update).
  3. The album is found by exact name or created; assets are added in posting order. Immich answering
     "duplicate" for an asset already in the album counts as done.
  4. Only when every image is in Immich and in the album does the owner get the images, caption, hashtags and alt
     text on Telegram (through ``hermes send`` or the Bot API). What was already sent is remembered (state file), so a retry sends only what is missing.
Re-running the same package therefore uploads nothing, adds nothing and sends nothing twice.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .builder import BuildRefused, build_package
from .delivery import DeliveryError, HermesSend, TelegramBot
from .immich import ImmichClient, ImmichError, read_key_file
from .package import Package, PackageRefused, load_package

log = logging.getLogger(__name__)

DELIVERY_MODES = ("hermes_send", "telegram_bot", "reply", "none")
TELEGRAM_LIMIT = 3900
JPEG_SUFFIXES = (".jpg", ".jpeg")


@dataclass
class Config:
    immich_url: str = ""
    immich_key_file: str = ""
    outbox_dir: str = ""
    state_dir: str = ""
    album_name: str = "Ready to Post"
    delivery: str = "hermes_send"            # hermes_send | telegram_bot | reply | none
    telegram_target: str = "telegram"        # hermes_send: the home channel, the owner's chat
    telegram_bot_token_file: str = ""        # telegram_bot: mode-600 file holding the bot token
    telegram_chat_id: str = ""               # telegram_bot: the owner's chat id
    hermes_bin: str = "hermes"
    as_document: bool = False
    max_edge: int = 2160
    send_timeout: float = 120.0
    source_dir: str = ""                     # prepare/list: the only folder images may be read from
    resize_to: int = 1080                    # prepare: scale wider images to this width (needs Pillow)
    approval_check: str = "off"              # "required": ask an approval hook before anything is uploaded


class _Failed(Exception):
    pass


# ---- state: what was already done for exactly this package ---------------------------------------------------------
class State:
    def __init__(self, directory: str):
        self.dir = Path(directory)
        self.file = self.dir / "ready-to-post-state.json"

    @contextlib.contextmanager
    def lock(self):
        import fcntl
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / ".lock", "w") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise _Failed("another Ready to Post run is in progress") from None
            yield

    def load(self) -> dict:
        try:
            data = json.loads(self.file.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".state-")
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=1, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.file)


# ---- Telegram, through Hermes's own `hermes send` (the bot token stays in Hermes's config) --------------------------
def _chunks(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    out, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            line, rest = line[:limit], line[limit:]
            out.append((current + line).strip("\n")); current = ""; line = rest
        if len(current) + len(line) + 1 > limit:
            out.append(current.strip("\n")); current = ""
        current += line + "\n"
    if current.strip():
        out.append(current.strip("\n"))
    return out


def _messages(pkg: Package) -> list[tuple[str, str]]:
    """The text messages, in order: [(id, text)]. Each starts with a letter so it can never be read as an option."""
    head = f"Ready to post ({pkg.post_id}, revision {pkg.revision})"
    msgs = [("caption", f"{head}\n\nCaption:\n{pkg.caption}")]
    if pkg.hashtags:
        msgs.append(("hashtags", "Hashtags:\n" + " ".join(pkg.hashtags)))
    alt = "Alt text:\n" + "\n".join(f"{i.name}: {i.alt_text}" for i in pkg.images)
    msgs += [(f"alt{n}" if n else "alt", c) for n, c in enumerate(_chunks(alt))]
    out = []
    for key, text in msgs:
        for n, chunk in enumerate(_chunks(text)):
            out.append((key if n == 0 else f"{key}.{n}", chunk))
    return out


def _sender(cfg: Config, runner, telegram_transport):
    if cfg.delivery == "hermes_send":
        return HermesSend(cfg.telegram_target, cfg.hermes_bin, runner, cfg.send_timeout)
    return TelegramBot(cfg.telegram_bot_token_file, cfg.telegram_chat_id, transport=telegram_transport,
                       timeout=cfg.send_timeout)


def _deliver(cfg: Config, pkg: Package, state: dict, save, sender) -> dict:
    sent_images = set(state.setdefault("sent_images", []))
    sent_text = set(state.setdefault("sent_text", []))
    errors = []
    for image in pkg.images:
        if image.name in sent_images:
            continue
        try:
            sender.send_media(image.path, cfg.as_document)
        except DeliveryError as exc:
            errors.append(f"{image.name}: {exc}")
            break                    # the carousel goes out in order: resume from this image on a retry
        sent_images.add(image.name)
        state["sent_images"] = sorted(sent_images); save()
    if len(sent_images) == len(pkg.images):
        for key, text in _messages(pkg):
            if key in sent_text:
                continue
            try:
                sender.send_text(text)
            except DeliveryError as exc:
                errors.append(f"{key}: {exc}")
                break
            sent_text.add(key)
            state["sent_text"] = sorted(sent_text); save()
    total_text = len(_messages(pkg))
    done = len(sent_images) == len(pkg.images) and len(sent_text) >= total_text
    return {"mode": cfg.delivery, "sent": done, "error": "; ".join(errors) or None}


def _reply(cfg: Config, pkg: Package) -> str:
    media = "\n".join(f"{'[[as_document]] ' if cfg.as_document else ''}MEDIA:{i.path}" for i in pkg.images)
    return media + "\n\n" + "\n\n".join(t for _, t in _messages(pkg))


# ---- the run -------------------------------------------------------------------------------------------------------
def _scrub(obj, secret: str | None):
    text = json.dumps(obj)
    if secret:
        text = text.replace(secret, "[key]")
    return json.loads(text)


def _int_or_none(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def run(cfg: Config, package_dir: str, *, post_id: str | None = None, revision: int | None = None, approval=None,
        resend: bool = False, dry_run: bool = False, transport=None, runner=subprocess.run,
        telegram_transport=None) -> dict:
    """File one package. ``post_id`` and ``revision``, when given, must match the package. ``approval`` is an
    optional ``(post_id, revision) -> None | reason`` hook; with ``approval_check: required`` it must say yes."""
    secret = None
    try:
        for name in ("immich_url", "immich_key_file", "outbox_dir", "state_dir"):
            if not getattr(cfg, name):
                return {"status": "error", "error": f"the setting {name} is not set"}
        if post_id is not None and (not isinstance(post_id, str) or not post_id.strip()):
            return {"status": "refused", "error": "Not uploaded: post_id must be text"}
        if revision is not None and (_int_or_none(revision) is None or revision < 1):
            return {"status": "refused", "error": "Not uploaded: revision must be a whole number from 1"}
        if cfg.approval_check not in ("required", "off"):
            return {"status": "error", "error": "approval_check must be required or off"}
        if cfg.delivery not in DELIVERY_MODES:
            return {"status": "error", "error": f"delivery must be one of {', '.join(DELIVERY_MODES)}"}
        sender = None
        if cfg.delivery in ("hermes_send", "telegram_bot"):
            try:
                sender = _sender(cfg, runner, telegram_transport)
            except DeliveryError as exc:
                return {"status": "error", "error": str(exc)}
        try:
            pkg = load_package(package_dir, outbox=cfg.outbox_dir, expect_post_id=post_id,
                               expect_revision=revision, max_edge=cfg.max_edge)
        except PackageRefused as exc:
            return {"status": "refused", "error": f"Not uploaded: {exc}"}
        if cfg.approval_check == "required":
            if approval is None:
                return {"status": "refused", "error": "Not uploaded: approval_check is required but no approval "
                        "hook is set up (see the README), or set approval_check: off"}
            try:
                problem = approval(pkg.post_id, pkg.revision)
            except Exception as exc:
                return {"status": "refused", "error": f"Not uploaded: the approval check failed ({type(exc).__name__})"}
            if problem:
                return {"status": "refused", "error": f"Not uploaded: {problem}"}
        summary = {"post_id": pkg.post_id, "revision": pkg.revision,
                   "images": [{"name": i.name, "bytes": i.size} for i in pkg.images], "hashtags": pkg.hashtags}
        if dry_run:
            return {"status": "dry_run", **summary}
        key = secret = read_key_file(cfg.immich_key_file)
        client = ImmichClient(cfg.immich_url, key, transport=transport)
        store = State(cfg.state_dir)
        with store.lock():
            everything = store.load()
            state = everything.setdefault(pkg.package_key, {})
            if resend:
                state["sent_images"], state["sent_text"] = [], []
            save = lambda: store.save(everything)           # noqa: E731
            result = _sync(cfg, pkg, client, state, save, summary, sender)
        return _scrub(result, secret)
    except (ImmichError, DeliveryError, _Failed) as exc:
        return _scrub({"status": "error", "error": str(exc)}, secret)
    except Exception as exc:                                  # the tool never raises into the agent loop
        log.exception("ready_to_post failed")
        return _scrub({"status": "error", "error": f"unexpected {type(exc).__name__}"}, secret)


def _sync(cfg, pkg, client, state, save, summary, sender) -> dict:
    rows = {i.name: {"name": i.name, "asset_id": None, "uploaded": False, "in_album": False, "error": None}
            for i in pkg.images}
    checks = client.bulk_check({i.name: i.sha1 for i in pkg.images})
    for image in pkg.images:
        row, check = rows[image.name], checks[image.name]
        if check["duplicate"]:
            if check.get("trashed"):
                row["error"] = "this image is already in Immich's trash; restore or empty it there, then retry"
            else:
                row["asset_id"] = check["asset_id"]
            continue
        try:
            got = client.upload(image.name, image.path.read_bytes(), image.sha1)
        except (ImmichError, OSError) as exc:
            row["error"] = f"upload failed: {exc}"
            continue
        row["asset_id"], row["uploaded"] = got["id"], got["status"] == "created"
    ids = [r["asset_id"] for r in rows.values() if r["asset_id"]]
    album = {"id": None, "name": cfg.album_name, "created": False}
    if len(ids) == len(rows):        # the album only ever receives a whole carousel
        album_id = client.find_album(cfg.album_name)
        if album_id is None:
            album_id, album["created"] = client.create_album(cfg.album_name), True
        album["id"] = album_id
        try:
            client.add_to_album(album_id, ids)
            for r in rows.values():
                r["in_album"] = bool(r["asset_id"])
        except ImmichError as exc:
            for r in rows.values():
                r["error"] = r["error"] or f"not added to the album: {exc}"
    state["assets"] = {n: r["asset_id"] for n, r in rows.items() if r["asset_id"]}
    state["album_id"] = album["id"]
    save()
    images = list(rows.values())
    complete = all(r["asset_id"] and r["in_album"] for r in images)
    out = {**summary, "images": images, "album": album, "telegram": {"mode": cfg.delivery, "sent": False,
           "error": None, "already": False}}
    if not complete:
        failed = [r["name"] for r in images if r["error"] or not r["in_album"]]
        out.update(status="partial", message=f"Not complete: {', '.join(failed)} failed. Nothing was sent to the "
                   "owner. Run it again for the same package: what is done is not repeated.")
        return out
    if sender is not None:
        was_done = len(state.get("sent_images", [])) == len(pkg.images) and len(state.get("sent_text", [])) >= len(_messages(pkg))
        tele = _deliver(cfg, pkg, state, save, sender)
        tele["already"] = was_done
        out["telegram"] = tele
        out["status"] = "complete" if tele["sent"] else "partial"
        out["message"] = (f"In Immich's {cfg.album_name} album and sent to the owner on Telegram." if tele["sent"]
                          else "In Immich, but Telegram delivery is unfinished; run it again to send what is missing.")
    elif cfg.delivery == "reply":
        out["telegram"] = {"mode": "reply", "sent": False, "error": None, "already": False}
        out["reply"] = _reply(cfg, pkg)
        out["status"] = "complete"
        out["message"] = (f"In Immich's {cfg.album_name} album. Put the `reply` text in your answer to the owner "
                          "exactly as it is: its MEDIA lines make the Hermes gateway attach the images.")
    else:
        out["status"] = "complete"
        out["message"] = f"In Immich's {cfg.album_name} album. Delivery is off."
    return out


# ---- preparing a package from images in source_dir ----------------------------------------------------------------
def _source_root(cfg: Config) -> Path:
    if not cfg.source_dir:
        raise BuildRefused("the setting source_dir is not set, so no images can be read")
    root = Path(cfg.source_dir).expanduser().resolve()
    if not root.is_dir():
        raise BuildRefused("source_dir does not exist")
    return root


def _inside(root: Path, relative: str) -> Path:
    path = (root / str(relative or "")).resolve()
    if path != root and not path.is_relative_to(root):
        raise BuildRefused(f"{relative} is outside source_dir")
    return path


def list_images(cfg: Config, folder: str = "", limit: int = 200) -> dict:
    """The sub-folders and JPEGs directly inside ``source_dir/folder`` (names only, newest first)."""
    try:
        root = _source_root(cfg)
        base = _inside(root, folder)
        if not base.is_dir():
            return {"status": "error", "error": f"{folder} is not a folder in source_dir"}
        folders, images = [], []
        for entry in base.iterdir():
            if entry.name.startswith("."):
                continue
            rel = str(entry.relative_to(root))
            if entry.is_dir():
                folders.append(rel)
            elif entry.suffix.lower() in JPEG_SUFFIXES and entry.is_file():
                info = entry.stat()
                images.append((info.st_mtime, {"path": rel, "bytes": info.st_size}))
        images.sort(key=lambda x: x[0], reverse=True)
        limit = max(1, min(int(limit or 200), 1000))
        return {"status": "ok", "folder": str(base.relative_to(root)) if base != root else "",
                "folders": sorted(folders), "images": [i for _, i in images[:limit]],
                "more": max(0, len(images) - limit)}
    except BuildRefused as exc:
        return {"status": "error", "error": str(exc)}
    except OSError as exc:
        return {"status": "error", "error": f"source_dir cannot be read ({type(exc).__name__})"}


def prepare(cfg: Config, images: list[str], caption: str, alt_text: list[str] | None = None,
            post_id: str | None = None) -> dict:
    """Write a package to the outbox from JPEGs inside ``source_dir``. Nothing is uploaded or sent."""
    try:
        if not cfg.outbox_dir:
            return {"status": "error", "error": "the setting outbox_dir is not set"}
        if not isinstance(images, list) or not all(isinstance(i, str) for i in images):
            return {"status": "refused", "error": "images must be a list of paths inside source_dir"}
        root = _source_root(cfg)
        sources = [_inside(root, name) for name in images]
        built = build_package(sources, caption, alt_text, outbox=cfg.outbox_dir, post_id=post_id,
                              max_edge=cfg.max_edge, resize_to=cfg.resize_to)
        return {"status": "prepared", **built,
                "next": "Show the owner the caption and images. Call ready_to_post with this package_dir, post_id and "
                        "revision only when the owner says to."}
    except (BuildRefused, PackageRefused) as exc:
        return {"status": "refused", "error": f"No package written: {exc}"}
    except OSError as exc:
        return {"status": "error", "error": f"could not write the package ({type(exc).__name__})"}
