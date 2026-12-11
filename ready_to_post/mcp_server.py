"""Ready to Post as an MCP server, for Claude, ChatGPT and any other MCP client.

    ready-to-post-mcp                      # stdio: Claude Desktop, Claude Code, other local clients
    ready-to-post-mcp --http --port 8765   # Streamable HTTP on 127.0.0.1, behind tailscale serve or funnel

Settings come from environment variables (see ``ENV``). Over HTTP the endpoint is ``/mcp/<secret>``, where the
secret is READY_TO_POST_HTTP_SECRET (32+ characters): ChatGPT connectors only support OAuth or no authentication,
so the unguessable path is what keeps strangers out when the server is reachable from the internet.
Needs the MCP Python SDK 2.x: ``pip install "mcp>=2"``.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from dataclasses import fields
from typing import Annotated

try:                                        # pydantic comes with the MCP SDK
    from pydantic import Field
except ImportError:                         # pragma: no cover - build_server explains what to install
    def Field(**_):                          # noqa: N802
        return None

from . import schemas
from .service import Config, list_images, prepare, run

ENV = {                                     # variable -> Config field
    "IMMICH_URL": "immich_url",
    "IMMICH_KEY_FILE": "immich_key_file",
    "READY_TO_POST_OUTBOX": "outbox_dir",
    "READY_TO_POST_STATE": "state_dir",
    "READY_TO_POST_SOURCE": "source_dir",
    "READY_TO_POST_ALBUM": "album_name",
    "READY_TO_POST_DELIVERY": "delivery",
    "TELEGRAM_BOT_TOKEN_FILE": "telegram_bot_token_file",
    "TELEGRAM_CHAT_ID": "telegram_chat_id",
    "READY_TO_POST_AS_DOCUMENT": "as_document",
    "READY_TO_POST_MAX_EDGE": "max_edge",
    "READY_TO_POST_RESIZE_TO": "resize_to",
}
MIN_SECRET = 32


def config_from_env(env=None) -> Config:
    env = os.environ if env is None else env
    defaults = {f.name: f.default for f in fields(Config)}
    values = {}
    for var, name in ENV.items():
        raw = env.get(var)
        if raw is None or raw == "":
            continue
        default = defaults[name]
        if isinstance(default, bool):
            values[name] = raw.strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(default, int):
            values[name] = int(raw)
        else:
            values[name] = os.path.expanduser(raw) if name.endswith(("_dir", "_file")) else raw
    if "delivery" not in values:            # without Hermes there is no `hermes send`
        values["delivery"] = "telegram_bot" if values.get("telegram_bot_token_file") else "none"
    return Config(**values)


def build_server(cfg: Config):
    try:
        from mcp.server.mcpserver import MCPServer
        from mcp.types import ToolAnnotations
    except ImportError as exc:                       # pragma: no cover - depends on the environment
        raise SystemExit('The MCP server needs the MCP Python SDK 2.x: pip install "mcp>=2"') from exc

    server = MCPServer(
        name="ready-to-post",
        title="Ready to Post (Immich)",
        instructions=("Helps the owner get Instagram posts ready: pick JPEGs with list_post_images, write a package "
                      "with prepare_post, show it to the owner, and only when they say so call ready_to_post to "
                      "file it in their Immich album and send it to them on Telegram. Nothing is ever posted to "
                      "Instagram or deleted."),
    )

    @server.tool(name="list_post_images", description=schemas.LIST_POST_IMAGES_DESCRIPTION,
                 annotations=ToolAnnotations(title="List images", read_only_hint=True, open_world_hint=False))
    def list_post_images(folder: Annotated[str, Field(description="A sub-folder of the source folder; empty for the top")] = "",
                         limit: Annotated[int, Field(description="At most this many images")] = 200) -> dict:
        return list_images(cfg, folder, limit)

    @server.tool(name="prepare_post", description=schemas.PREPARE_POST_DESCRIPTION,
                 annotations=ToolAnnotations(title="Prepare a post", read_only_hint=False, destructive_hint=False,
                                             idempotent_hint=False, open_world_hint=False))
    def prepare_post(images: Annotated[list[str], Field(description="Image paths relative to the source folder, in posting order")],
                     caption: Annotated[str, Field(description="The Instagram caption, hashtags included")],
                     alt_text: Annotated[list[str] | None, Field(description="One alt text per image, in order")] = None,
                     post_id: Annotated[str | None, Field(description="Optional short id (a-z, 0-9, -)")] = None) -> dict:
        return prepare(cfg, images, caption, alt_text, post_id)

    @server.tool(name="ready_to_post", description=schemas.READY_TO_POST_DESCRIPTION,
                 annotations=ToolAnnotations(title="File in Immich and send to Telegram", read_only_hint=False,
                                             destructive_hint=False, idempotent_hint=True, open_world_hint=True))
    def ready_to_post(package_dir: Annotated[str, Field(description="The package folder prepare_post returned")],
                      post_id: Annotated[str | None, Field(description="The post_id prepare_post returned")] = None,
                      revision: Annotated[int | None, Field(description="The revision prepare_post returned")] = None,
                      dry_run: Annotated[bool, Field(description="Only check the package")] = False,
                      resend: Annotated[bool, Field(description="Send the Telegram messages again")] = False) -> dict:
        return run(cfg, package_dir, post_id=post_id, revision=revision, dry_run=dry_run, resend=resend)

    return server


def http_app(server, secret: str, allowed_hosts: list[str]):
    """The Streamable HTTP app at /mcp/<secret>, checking the Host header against ``allowed_hosts``."""
    from mcp.server.transport_security import TransportSecuritySettings
    if len(secret or "") < MIN_SECRET or not secret.replace("-", "").replace("_", "").isalnum():
        raise SystemExit(f"READY_TO_POST_HTTP_SECRET must be at least {MIN_SECRET} letters, digits, - or _ "
                         "(try: python -c 'import secrets; print(secrets.token_urlsafe(32))')")
    hosts = ["127.0.0.1:*", "localhost:*", *allowed_hosts]
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                                         allowed_origins=[f"https://{h}" for h in allowed_hosts])
    return server.streamable_http_app(streamable_http_path=f"/mcp/{secret}", stateless_http=True,
                                      json_response=True, transport_security=security, host="127.0.0.1")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="ready-to-post-mcp", description=__doc__.split("\n\n")[0])
    parser.add_argument("--http", action="store_true", help="serve Streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="HTTP port (default 8765)")
    parser.add_argument("--check", action="store_true",
                        help="check the settings, Immich and Telegram, then exit (uploads and sends nothing)")
    args = parser.parse_args(argv)
    if args.check:
        from .check import check, report
        raise SystemExit(report(check(config_from_env(), http=args.http)))
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)    # stdout is the stdio transport
    server = build_server(config_from_env())
    if not args.http:
        server.run("stdio")
        return
    import uvicorn
    hosts = [h.strip() for h in os.environ.get("READY_TO_POST_ALLOWED_HOSTS", "").split(",") if h.strip()]
    app = http_app(server, os.environ.get("READY_TO_POST_HTTP_SECRET", ""), hosts)
    # access_log=False: the request path holds the secret, so it must never reach a log
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
