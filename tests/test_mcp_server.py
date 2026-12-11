"""The MCP server for Claude, ChatGPT and other clients. Needs the MCP SDK 2.x (pip install "mcp>=2")."""
import asyncio
import json
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

pytest.importorskip("mcp.server.mcpserver")
uvicorn = pytest.importorskip("uvicorn")

from helpers import jpeg  # noqa: E402
from ready_to_post.mcp_server import build_server, config_from_env, http_app  # noqa: E402

SECRET = "s3cret-path_" + "a" * 30


def test_config_from_env_reads_settings_and_picks_delivery(tmp_path):
    cfg = config_from_env({"IMMICH_URL": "http://immich:2283/api", "READY_TO_POST_MAX_EDGE": "1440",
                           "READY_TO_POST_AS_DOCUMENT": "true", "READY_TO_POST_OUTBOX": "~/outbox"})
    assert cfg.immich_url == "http://immich:2283/api" and cfg.max_edge == 1440 and cfg.as_document is True
    assert cfg.delivery == "none" and not cfg.outbox_dir.startswith("~")
    assert config_from_env({"TELEGRAM_BOT_TOKEN_FILE": "/k"}).delivery == "telegram_bot"
    assert config_from_env({"READY_TO_POST_DELIVERY": "reply"}).delivery == "reply"


def test_three_tools_with_honest_annotations():
    tools = {t.name: t for t in asyncio.run(build_server(config_from_env({})).list_tools())}
    assert set(tools) == {"list_post_images", "prepare_post", "ready_to_post"}
    assert tools["list_post_images"].annotations.read_only_hint is True
    assert tools["prepare_post"].annotations.destructive_hint is False
    rtp = tools["ready_to_post"].annotations
    assert rtp.read_only_hint is False and rtp.idempotent_hint is True and rtp.open_world_hint is True
    assert tools["prepare_post"].input_schema["required"] == ["images", "caption"]
    assert "description" in tools["prepare_post"].input_schema["properties"]["images"]


def test_tools_call_through_to_the_service(tmp_path):
    src, outbox = tmp_path / "photos", tmp_path / "outbox"
    src.mkdir(), outbox.mkdir()
    (src / "a.jpg").write_bytes(jpeg(1))
    server = build_server(config_from_env({"READY_TO_POST_SOURCE": str(src), "READY_TO_POST_OUTBOX": str(outbox)}))
    listed = asyncio.run(server.call_tool("list_post_images", {}))
    assert "a.jpg" in json.dumps(listed, default=str)
    asyncio.run(server.call_tool("prepare_post", {"images": ["a.jpg"], "caption": "Hi", "post_id": "one"}))
    assert (outbox / "one-r1" / "package.json").exists()


def test_http_needs_a_long_secret():
    server = build_server(config_from_env({}))
    for bad in ("", "short", "x" * 31, "has spaces" + "x" * 30, "a/b" + "x" * 40):
        with pytest.raises(SystemExit):
            http_app(server, bad, [])


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def http_server():
    port = free_port()
    app = http_app(build_server(config_from_env({})), SECRET, ["box.tailnet.ts.net"])
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield port
    srv.should_exit = True
    thread.join(5)


def post(port, path, payload, host=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json, text/event-stream",
                                          "MCP-Protocol-Version": "2025-06-18", **({"Host": host} if host else {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}


def test_http_serves_the_secret_path_and_lists_tools(http_server):
    status, body = post(http_server, f"/mcp/{SECRET}", INIT)
    assert status == 200 and b"ready-to-post" in body
    status, body = post(http_server, f"/mcp/{SECRET}", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert status == 200 and b"prepare_post" in body
    status, _ = post(http_server, f"/mcp/{SECRET}", INIT, host="box.tailnet.ts.net")
    assert status == 200


def test_http_refuses_wrong_paths_and_unknown_hosts(http_server):
    assert post(http_server, "/mcp", INIT)[0] == 404
    assert post(http_server, f"/mcp/{SECRET[:-1]}", INIT)[0] == 404
    assert post(http_server, f"/mcp/{SECRET}", INIT, host="evil.example.com")[0] in (403, 421)
