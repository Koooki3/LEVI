"""scripts/agent_guard.py: the PreToolUse guard that replaces the safety prose for coding agents.

Each case names the rule it stands for; a refusal must name that rule so the agent knows why.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("levi_agent_guard", ROOT / "scripts" / "agent_guard.py")
guard = importlib.util.module_from_spec(_spec)
sys.modules["levi_agent_guard"] = guard
_spec.loader.exec_module(guard)

W = str(guard.WORKSPACE)
H = str(guard.HOME)
OTHER = str(guard.WORKSPACE.parent / "someone-else")
ENV = {"PWD": f"{W}/LEVI/lab/worktrees/x"}

REFUSED = [
    ("robot-ports", "curl http://localhost:8000/health"),
    ("robot-ports", "python3 -c 'import socket; socket.create_connection((\"127.0.0.1\", 5000))'"),
    ("robot-ports", "websocat ws://10.42.0.1:8010"),
    ("robot-ports", "uv run serve --port 8000"),
    ("kill-f", "pkill -f levi"),
    ("kill-f", "pgrep -fa python"),
    ("kill-f", "killall python3"),
    ("dev-server", "bun run dev"),
    ("dev-server", "bunx next dev -p 3001"),
    ("bun-only", "npm install"),
    ("bun-only", "cd web && yarn add x"),
    ("push", "git push origin main"),
    ("push", "git -C LEVI push origin feat/x"),
    ("push", "git push -f origin x"),
    ("push", "bash lab/levi-hub/deploy_push.sh --force feat/x"),
    ("push", "git config user.email x@example.invalid"),
    ("push", "git config --global user.name 'A B'"),
    ("push", "git config --unset user.name"),
    ("push", "git config set user.name x"),
    ("push", "git -C repo config --add core.x y"),
    ("secrets", "cat .env"),
    ("secrets", f"grep TOKEN {W}/LEVI/.env"),
    ("secrets", "cat ~/.codex/auth.json"),
    ("blind", "ls lab/levi-hub/gold/work/generic-frozen"),
    ("blind", "cat lab/levi-hub/gold/frozen/confirm3a-v1.json"),
    ("others", f"ls {OTHER}"),
    ("others", "cat /root/.bashrc"),
    ("read-only", f"rm -rf {W}/data_robot/x"),
    ("read-only", f"echo x > {W}/LEVI/.state/outputs/a.json"),
]
ALLOWED = [
    "uv run pytest tests/test_x.py",
    "bash lab/levi-hub/deploy_push.sh feat/x",
    "git config --get user.name",
    "git config user.name",
    "git config user.name; git log -2",
    "git config --show-origin --get-regexp '^user\\.'",
    "git config user.email 2>/dev/null || true",
    'echo "$(git config user.email)"',
    "git config --list",
    "cat .env.example",
    "bash scripts/dev-env.sh --agent",
    "curl http://localhost:7860/api/health",
    "ss -ltnp",
    f"ls {W}/LEVI/lab/worktrees/x/.state/tmp",
    "git commit -m 'fix: port 8000 is documented'",
]


@pytest.mark.parametrize(("rule", "cmd"), REFUSED)
def test_refuses_with_the_rule_name(rule, cmd):
    hit = guard.check_bash(cmd, ENV)
    assert hit is not None, cmd
    assert hit[0] == rule and f"[{rule}]" in hit[1]


@pytest.mark.parametrize("cmd", ALLOWED)
def test_allows_ordinary_work(cmd):
    assert guard.check_bash(cmd, ENV) is None


def test_blind_access_is_explicit_for_a_gold_annotator():
    cmd = "ls lab/levi-hub/gold/work/generic-frozen"
    assert guard.check_bash(cmd, {**ENV, "LEVI_BLIND_ACCESS": "1"}) is None


@pytest.mark.parametrize(
    ("tool", "payload", "rule"),
    [
        ("Read", {"file_path": f"{W}/LEVI/.env"}, "secrets"),
        ("Edit", {"file_path": f"{W}/LEVI/.state/outputs/LEVI/x.json"}, "read-only"),
        ("Write", {"file_path": f"{H}/.claude/settings.json"}, "read-only"),
        ("Grep", {"path": f"{W}/LEVI/lab/levi-hub/gold/work/screws-frozen"}, "blind"),
        ("Glob", {"pattern": f"{OTHER}/**"}, "others"),
    ],
)
def test_file_tools_are_checked(tool, payload, rule):
    hit = guard.decide({"tool_name": tool, "tool_input": payload, "cwd": ENV["PWD"]}, {})
    assert hit is not None and hit[0] == rule


def test_own_memory_and_worktree_state_stay_writable():
    for path in (str(guard.OWN_MEMORY / "x.md"), f"{W}/LEVI/lab/worktrees/x/.state/tmp/a"):
        assert guard.decide({"tool_name": "Write", "tool_input": {"file_path": path}}, {}) is None


def test_the_hook_exits_2_with_the_reason_on_stderr():
    event = {"tool_name": "Bash", "tool_input": {"command": "curl localhost:8000"}}
    done = subprocess.run([sys.executable, str(ROOT / "scripts" / "agent_guard.py")], input=json.dumps(event),
                          capture_output=True, text=True, check=False)
    assert done.returncode == 2 and "[robot-ports]" in done.stderr
    ok = subprocess.run([sys.executable, str(ROOT / "scripts" / "agent_guard.py")], input="not json",
                        capture_output=True, text=True, check=False)
    assert ok.returncode == 0


def test_project_settings_wire_the_guard_for_every_tool_it_checks():
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    entries = settings["hooks"]["PreToolUse"]
    wired = [e for e in entries if any("scripts/agent_guard.py" in h["command"] for h in e["hooks"])]
    assert wired, ".claude/settings.json must run scripts/agent_guard.py before tool calls"
    tools = set(wired[0]["matcher"].split("|"))
    assert {"Bash", "Read", "Edit", "Write", "Grep", "Glob"} <= tools


def test_robot_ports_match_the_test_network_guard():
    from tests import conftest

    assert set(guard.ROBOT_PORTS) <= set(conftest.PROTECTED_PORTS)
