"""``ready-to-post-mcp --check``: check a setup without uploading or sending anything.

It reads the key files, asks Immich for the album by name (album.read), asks Telegram for the bot's name (getMe),
and looks at the folders. It prints no secret.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from .delivery import DeliveryError, TelegramBot
from .immich import ImmichClient, ImmichError, read_key_file
from .service import DELIVERY_MODES, Config

OK, WARN, FAIL = "ok", "warn", "FAIL"


def _folder(label: str, path: str, *, required: bool, writable: bool) -> tuple[str, str]:
    if not path:
        return (FAIL if required else WARN), f"{label} is not set"
    p = Path(path).expanduser()
    if not p.is_dir():
        return FAIL, f"{label} does not exist: create {p}"
    if writable and not os.access(p, os.W_OK):
        return FAIL, f"{label} is not writable by this user"
    if not os.access(p, os.R_OK | os.X_OK):
        return FAIL, f"{label} is not readable by this user"
    return OK, f"{label} is ready"


def check(cfg: Config, *, http: bool = False, env=None, transport=None, telegram_transport=None) -> list[tuple[str, str]]:
    env = os.environ if env is None else env
    out: list[tuple[str, str]] = []

    # Immich
    if not cfg.immich_url:
        out.append((FAIL, "IMMICH_URL is not set"))
    elif not cfg.immich_key_file:
        out.append((FAIL, "IMMICH_KEY_FILE is not set"))
    else:
        try:
            client = ImmichClient(cfg.immich_url, read_key_file(cfg.immich_key_file), transport=transport, timeout=15)
            album = client.find_album(cfg.album_name)
            out.append((OK, f"Immich answered with this key; the album '{cfg.album_name}' "
                            + ("exists" if album else "will be created on the first post")))
        except ImmichError as exc:
            out.append((FAIL, f"Immich: {exc}. Check IMMICH_URL (it ends in /api) and the key's album.read permission"))
        except Exception as exc:                      # a bad URL, a refused connection
            out.append((FAIL, f"Immich could not be reached ({type(exc).__name__}). Check IMMICH_URL"))

    # Folders
    out.append(_folder("The outbox (READY_TO_POST_OUTBOX)", cfg.outbox_dir, required=True, writable=True))
    state = Path(cfg.state_dir).expanduser() if cfg.state_dir else None
    if state is None:
        out.append((FAIL, "The state folder (READY_TO_POST_STATE) is not set"))
    elif state.is_dir() or (state.parent.is_dir() and os.access(state.parent, os.W_OK)):
        out.append((OK, "The state folder is ready"))
    else:
        out.append((FAIL, f"The state folder cannot be created: create {state}"))
    status, msg = _folder("The source folder (READY_TO_POST_SOURCE)", cfg.source_dir, required=False, writable=False)
    if status == WARN:
        msg += ", so list_post_images and prepare_post are off"
    out.append((status, msg))

    # Delivery
    if cfg.delivery not in DELIVERY_MODES:
        out.append((FAIL, f"delivery must be one of {', '.join(DELIVERY_MODES)}"))
    elif cfg.delivery == "telegram_bot":
        try:
            bot = TelegramBot(cfg.telegram_bot_token_file, cfg.telegram_chat_id, transport=telegram_transport,
                              timeout=15)
            name = bot.bot_name()
            out.append((OK, f"Telegram bot @{name} answered; posts go to chat {bot.chat_id}"))
        except DeliveryError as exc:
            out.append((FAIL, f"Telegram: {exc}"))
    elif cfg.delivery == "hermes_send":
        found = shutil.which(cfg.hermes_bin)
        out.append((OK, "hermes is installed") if found else (FAIL, f"{cfg.hermes_bin} was not found on PATH"))
    else:
        out.append((WARN, f"delivery is {cfg.delivery}: nothing is sent to Telegram"))

    # Images
    try:
        import PIL  # noqa: F401
        out.append((OK, "Pillow is installed: prepare_post can rotate and resize"))
    except ImportError:
        out.append((WARN, "Pillow is not installed: prepare_post only takes upright JPEGs no larger than max_edge"))

    # HTTP mode
    if http:
        secret = env.get("READY_TO_POST_HTTP_SECRET", "")
        from .mcp_server import MIN_SECRET
        if len(secret) < MIN_SECRET or not secret.replace("-", "").replace("_", "").isalnum():
            out.append((FAIL, f"READY_TO_POST_HTTP_SECRET must be at least {MIN_SECRET} letters, digits, - or _"))
        else:
            out.append((OK, "READY_TO_POST_HTTP_SECRET is long enough"))
        hosts = [h.strip() for h in env.get("READY_TO_POST_ALLOWED_HOSTS", "").split(",") if h.strip()]
        if hosts:
            out.append((OK, f"Requests for {', '.join(hosts)} are allowed"))
        else:
            out.append((WARN, "READY_TO_POST_ALLOWED_HOSTS is empty: only localhost works, not Tailscale"))
    return out


def report(results: list[tuple[str, str]]) -> int:
    for status, message in results:
        print(f"[{status:>4}] {message}")
    failed = sum(1 for s, _ in results if s == FAIL)
    print("All set." if not failed else f"{failed} problem(s) to fix.")
    return 1 if failed else 0
