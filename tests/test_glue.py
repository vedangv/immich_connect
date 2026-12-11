"""The Hermes glue: settings coercion and the approval hook over another MCP server."""
import json

import pytest

from ready_to_post import _coerce, make_handlers, mcp_approval


class Ctx:
    def __init__(self, settings=None, reply=None):
        self.settings, self.reply, self.calls = settings or {}, reply, []

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def call_mcp(self, server, tool, args, timeout=None):
        self.calls.append((server, tool, args))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_coerce_handles_yaml_types():
    assert _coerce(False, "off") == "off" and _coerce(True, "off") == "on"
    assert _coerce("yes", False) is True and _coerce("0", True) is False
    assert _coerce("2160", 1080) == 2160 and _coerce(None, 5) == 5


@pytest.mark.parametrize("result, expected", [
    ({"approved": True}, None),
    (json.dumps({"approved": True}), None),
    ([{"type": "text", "text": json.dumps({"approved": False, "reason": "caption changed"})}], "caption changed"),
    ({"structuredContent": {"approved": False}}, "did not approve"),
    ({"approved": "yes"}, "did not approve"),
])
def test_mcp_approval_reads_the_answer(result, expected):
    ctx = Ctx(reply={"ok": True, "result": result})
    check = mcp_approval(ctx, "approvals", "check_post")
    answer = check("post-1", 2)
    assert (answer is None) if expected is None else (expected in answer)
    assert ctx.calls == [("approvals", "check_post", {"post_id": "post-1", "revision": 2})]


@pytest.mark.parametrize("reply", [{"ok": False}, {"ok": True, "result": "nonsense"}, {"ok": True, "result": {}}])
def test_mcp_approval_raises_on_anything_it_cannot_read(reply):
    with pytest.raises(RuntimeError):
        mcp_approval(Ctx(reply=reply), "s", "t")("p", 1)


def test_handlers_never_raise_and_return_json(tmp_path):
    ctx = Ctx(settings={"outbox_dir": str(tmp_path / "missing"), "source_dir": str(tmp_path)})
    h = make_handlers(ctx)
    for name, args in (("ready_to_post", {"package_dir": "/nope"}), ("prepare_post", {"images": ["a.jpg"]}),
                       ("list_post_images", {}), ("ready_to_post", "not a dict")):
        out = json.loads(h[name](args))
        assert out["status"] in ("ok", "refused", "error"), (name, out)


def test_an_approval_server_makes_approval_required(tmp_path):
    ctx = Ctx(settings={"approval_mcp_server": "s", "approval_mcp_tool": "t", "outbox_dir": str(tmp_path)},
              reply=RuntimeError("down"))
    out = json.loads(make_handlers(ctx)["ready_to_post"]({"package_dir": str(tmp_path / "x")}))
    assert out["status"] in ("refused", "error")
