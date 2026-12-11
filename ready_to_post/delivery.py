"""Ways to hand a post to its owner on Telegram.

``HermesSend`` runs Hermes Agent's own ``hermes send`` (the bot token stays in Hermes's config).
``TelegramBot`` calls the Telegram Bot API directly with a token read from a mode-600 file, for use without Hermes.
Both only ever message the one configured chat: the owner.
"""
from __future__ import annotations

import json
import re
import subprocess
import uuid
from pathlib import Path

from .immich import _urllib_transport, read_secret_file

HERMES_TARGET = re.compile(r"telegram(:[-\w#.@]+){0,2}")
CHAT_ID = re.compile(r"-?\d{1,20}")
API = "https://api.telegram.org"


class DeliveryError(Exception):
    """A failed delivery. The message never contains a token."""


class HermesSend:
    def __init__(self, target: str = "telegram", hermes_bin: str = "hermes", runner=subprocess.run,
                 timeout: float = 120.0):
        if not HERMES_TARGET.fullmatch(target or ""):
            raise DeliveryError("telegram_target must be telegram or telegram:<chat>: the owner only")
        self.target, self.bin, self.runner, self.timeout = target, hermes_bin, runner, timeout

    def _run(self, text: str) -> None:
        # "--" ends option parsing (argparse positional), so text such as "--help" is never read as a flag
        argv = [self.bin, "send", "--to", self.target, "--", text]
        try:
            done = self.runner(argv, capture_output=True, text=True, timeout=self.timeout, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise DeliveryError(f"could not run hermes send ({type(exc).__name__})") from None
        if done.returncode != 0:
            raise DeliveryError(f"hermes send exited {done.returncode}: {(done.stderr or '').strip()[:200]}")

    def send_media(self, path: Path, as_document: bool = False) -> None:
        self._run(f"{'[[as_document]] ' if as_document else ''}MEDIA:{path}")

    def send_text(self, text: str) -> None:
        self._run(text)


def _multipart(fields: dict[str, str], file_field: str | None, path: Path | None) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = []
    for name, value in fields.items():
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    if file_field and path is not None:
        out.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{path.name}"\r\n'
                    'Content-Type: image/jpeg\r\n\r\n').encode() + path.read_bytes() + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


class TelegramBot:
    """sendPhoto / sendDocument / sendMessage to one chat. The token is only ever in the request URL."""

    def __init__(self, token_file: str, chat_id: str, *, transport=None, timeout: float = 120.0, api: str = API):
        self._token = read_secret_file(token_file, "the Telegram bot token file", DeliveryError)
        chat_id = str(chat_id or "").strip()
        if not CHAT_ID.fullmatch(chat_id):
            raise DeliveryError("telegram_chat_id must be the numeric id of your own chat with the bot")
        self.chat_id = chat_id
        self._transport = transport or _urllib_transport
        self._timeout = timeout
        self._api = api.rstrip("/")

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "[token]") if self._token else text

    def _call(self, method: str, fields: dict, file_field: str | None = None, path: Path | None = None) -> dict:
        body, ctype = _multipart({k: str(v) for k, v in fields.items()}, file_field, path)
        url = f"{self._api}/bot{self._token}/{method}"
        try:
            status, content = self._transport("POST", url, {"Content-Type": ctype}, body, self._timeout)
        except Exception as exc:                       # network errors can quote the URL, which holds the token
            raise DeliveryError(f"Telegram {method} failed ({type(exc).__name__})") from None
        try:
            answer = json.loads(content or b"{}")
        except ValueError:
            answer = {}
        if status >= 300 or not answer.get("ok"):
            reason = self._scrub(str(answer.get("description") or ""))[:200]
            raise DeliveryError(f"Telegram {method} answered {status}" + (f": {reason}" if reason else ""))
        return answer

    def send_media(self, path: Path, as_document: bool = False) -> None:
        method, field = ("sendDocument", "document") if as_document else ("sendPhoto", "photo")
        self._call(method, {"chat_id": self.chat_id}, field, Path(path))

    def bot_name(self) -> str:
        """The bot's @username (getMe), to check the token without sending anything."""
        result = self._call("getMe", {}).get("result") or {}
        return str(result.get("username") or "")

    def send_text(self, text: str) -> None:
        self._call("sendMessage", {"chat_id": self.chat_id, "text": text, "disable_web_page_preview": "true"})
