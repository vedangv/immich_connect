"""Loads the plugin through Hermes Agent v0.23.4's own discovery, in a throwaway HERMES_HOME.

Skipped unless HERMES_SRC points at a v0.23.4 checkout and the tests run in a Python (>=3.14) with its dependencies.
No network, no real Immich or Telegram: the plugin's settings point at a key file and a folder that do not exist,
so the call must come back as a clean refusal or error, proving registration, the schema and the handler wiring.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = os.environ.get("HERMES_SRC")
pytestmark = pytest.mark.skipif(not SRC or not Path(SRC, "hermes_cli", "plugins.py").exists(),
                                reason="HERMES_SRC (a hermes-agent v0.23.4 checkout) is not set")

PLUGIN = Path(__file__).resolve().parents[1] / "ready_to_post"

SCRIPT = r'''
import json, os, sys
sys.path.insert(0, os.environ["HERMES_SRC"])
import model_tools                       # importing it runs discover_plugins()
from hermes_cli.plugins import discover_plugins, get_plugin_manager
discover_plugins(force=True)
from tools.registry import registry
mgr = get_plugin_manager()
entry = registry.get_entry("ready_to_post")
out = {"registered": entry is not None,
       "toolset": getattr(entry, "toolset", None),
       "skills": sorted(mgr._plugin_skills),
       "schema_name": (entry.schema or {}).get("name") if entry else None,
       "others": [registry.get_entry(n) is not None for n in ("prepare_post", "list_post_images")]}
if entry:
    out["result"] = json.loads(entry.handler({"package_dir": "/nonexistent/outbox/x-12345678", "post_id": "a", "revision": 1}, task_id="t"))
print("RESULT:" + json.dumps(out))
'''


def test_registers_through_real_discovery(tmp_path):
    home = tmp_path / "hermes-home"
    (home / "plugins").mkdir(parents=True)
    os.symlink(PLUGIN, home / "plugins" / "ready_to_post")
    (home / "config.yaml").write_text(
        "plugins:\n  enabled:\n    - ready_to_post\n  entries:\n    ready_to_post:\n      settings:\n"
        f"        immich_url: http://127.0.0.1:9/api\n        immich_key_file: {tmp_path}/nokey\n"
        f"        outbox_dir: {tmp_path}/outbox\n        state_dir: {tmp_path}/state\n        delivery: none\n")
    env = {**os.environ, "HERMES_HOME": str(home), "HOME": str(tmp_path), "HERMES_ACCEPT_HOOKS": "1"}
    done = subprocess.run([sys.executable, "-I", "-c", SCRIPT], env={**env, "PYTHONPATH": ""}, text=True,
                          capture_output=True, timeout=120, cwd=str(tmp_path))
    line = next((l for l in done.stdout.splitlines() if l.startswith("RESULT:")), None)
    assert line, done.stdout[-1500:] + done.stderr[-1500:]
    out = json.loads(line[7:])
    assert out["registered"] and out["schema_name"] == "ready_to_post" and out["others"] == [True, True]
    assert "ready_to_post:ready-to-post" in out["skills"]
    assert out["result"]["status"] == "refused"


ARGV_SCRIPT = r'''
import argparse, json, os, sys
sys.path.insert(0, os.environ["HERMES_SRC"])
from hermes_cli.send_cmd import register_send_subparser
top = argparse.ArgumentParser(); sub = top.add_subparsers(dest="cmd")
register_send_subparser(sub)
out = []
for text in json.loads(os.environ["TEXTS"]):
    ns = top.parse_args(["send", "--to", "telegram", "--", text])
    out.append([ns.to, ns.message])
print("RESULT:" + json.dumps(out))
'''


def test_real_hermes_send_parser_reads_dash_text_as_the_message(tmp_path):
    texts = ["--help is the caption", "-s sneaky", "--file /etc/passwd"]
    done = subprocess.run([sys.executable, "-I", "-c", ARGV_SCRIPT], text=True, capture_output=True, timeout=120,
                          env={**os.environ, "TEXTS": json.dumps(texts), "HOME": str(tmp_path), "PYTHONPATH": "",
                               "HERMES_HOME": str(tmp_path / "h")}, cwd=str(tmp_path))
    line = next((l for l in done.stdout.splitlines() if l.startswith("RESULT:")), None)
    assert line, done.stdout[-800:] + done.stderr[-800:]
    assert [m for _, m in json.loads(line[7:])] == texts
