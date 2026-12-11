"""Ready to Post: file Instagram-ready posts in an Immich album and hand them to the owner on Telegram.

This module is the Hermes Agent plugin (plugin.yaml + register(ctx)). Settings live under
``plugins.entries.ready_to_post.settings`` in Hermes's config.yaml. The Immich key is not a setting, only the path of
its mode-600 file is. ``ready_to_post.mcp_server`` serves the same tools to Claude, ChatGPT and other MCP clients.
"""
from __future__ import annotations

import json
import logging
from dataclasses import fields
from pathlib import Path

from . import schemas
from .service import Config, list_images, prepare, run

logger = logging.getLogger(__name__)

DEFAULTS = {f.name: f.default for f in fields(Config)}
EXTRA = {"approval_mcp_server": "", "approval_mcp_tool": ""}


def _coerce(value, default):
    if value is None:
        return default
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if isinstance(default, str) and isinstance(value, bool):
        return "on" if value else "off"           # YAML reads a bare off as false
    if isinstance(default, (int, float)) and isinstance(value, str):
        return type(default)(value.strip())
    return type(default)(value)


def _settings(ctx) -> tuple[Config, dict]:
    values = {k: _coerce(ctx.get_config(k, d), d) for k, d in DEFAULTS.items()}
    extra = {k: str(ctx.get_config(k, d) or "") for k, d in EXTRA.items()}
    return Config(**values), extra


def _parse_json_objects(value):
    """Every dict found in an MCP result: a dict, a JSON string, or a list of content blocks."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if isinstance(value, dict):
        found = [value]
        for key in ("text", "result", "structuredContent", "content"):
            if key in value:
                found += _parse_json_objects(value[key])
        return found
    if isinstance(value, list):
        return [d for item in value for d in _parse_json_objects(item)]
    return []


def mcp_approval(ctx, server: str, tool: str):
    """An approval hook that asks another MCP server Hermes knows. The tool gets ``{post_id, revision}`` and must
    answer a JSON object with ``approved: true``, or ``approved: false`` and a ``reason``. Anything else refuses."""
    def check(post_id: str, revision: int):
        reply = ctx.call_mcp(server, tool, {"post_id": post_id, "revision": revision}, timeout=30)
        if not reply.get("ok"):
            raise RuntimeError("the approval server answered an error")
        for obj in _parse_json_objects(reply.get("result")):
            if "approved" in obj:
                if obj.get("approved") is True:
                    return None
                return str(obj.get("reason") or "the approval server did not approve this revision")[:300]
        raise RuntimeError("the approval server's answer was not understood")
    return check


def _guarded(fn):
    def handler(args: dict, **kwargs) -> str:
        """Handler: JSON string in, JSON string out, never raises."""
        try:
            result = fn(args if isinstance(args, dict) else {})
        except Exception as exc:
            logger.error("ready_to_post failed: %s", type(exc).__name__)
            result = {"status": "error", "error": f"unexpected {type(exc).__name__}"}
        return json.dumps(result)
    return handler


def make_handlers(ctx):
    def ready_to_post(args):
        cfg, extra = _settings(ctx)
        approval = None
        if extra["approval_mcp_server"] and extra["approval_mcp_tool"]:
            approval = mcp_approval(ctx, extra["approval_mcp_server"], extra["approval_mcp_tool"])
            cfg.approval_check = "required"
        revision = args.get("revision")
        return run(cfg, str(args.get("package_dir") or ""), post_id=args.get("post_id") or None,
                   revision=revision if isinstance(revision, int) and not isinstance(revision, bool) else None,
                   approval=approval, dry_run=bool(args.get("dry_run")), resend=bool(args.get("resend")))

    def prepare_post(args):
        cfg, _ = _settings(ctx)
        return prepare(cfg, args.get("images") or [], args.get("caption") or "", args.get("alt_text") or None,
                       args.get("post_id") or None)

    def list_post_images(args):
        cfg, _ = _settings(ctx)
        return list_images(cfg, str(args.get("folder") or ""), args.get("limit") or 200)

    return {"ready_to_post": _guarded(ready_to_post), "prepare_post": _guarded(prepare_post),
            "list_post_images": _guarded(list_post_images)}


def make_handler(ctx):
    """The ready_to_post handler alone."""
    return make_handlers(ctx)["ready_to_post"]


def register(ctx) -> None:
    handlers = make_handlers(ctx)
    for schema, emoji in ((schemas.READY_TO_POST, "📮"), (schemas.PREPARE_POST, "🖼️"),
                          (schemas.LIST_POST_IMAGES, "📂")):
        ctx.register_tool(name=schema["name"], toolset="ready_to_post", schema=schema,
                          handler=handlers[schema["name"]], emoji=emoji)
    skill = Path(__file__).parent / "skills" / "ready-to-post" / "SKILL.md"
    if skill.exists():
        ctx.register_skill("ready-to-post", skill)
