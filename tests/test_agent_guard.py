"""scripts/agent_guard.py: the PreToolUse guard that replaces the safety prose for coding agents.

Each case names the rule it stands for; a refusal must name that rule so the agent knows why.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import scaled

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
    # independent review 2026-12-11: bypasses that got through
    ("push", "bash lab/levi-hub/deploy_push.sh feat/x && git push origin HEAD:main"),
    ("push", "git --no-pager push"),
    ("push", "git -c a=b -C LEVI push"),
    ("push", 'git -C "my repo" push'),
    ("push", '"git" push origin x'),
    ("push", "env -u X git push"),
    ("push", "bash -c 'git push origin x'"),
    ("push", "cd x\ngit push"),
    ("push", "git push origin +main"),
    ("secrets", "cat .env.local"),
    ("secrets", "cat LEVI/.env.production"),
    ("secrets", "cat .state/agent/human.key"),
    ("secrets", f"cat {H}/.cache/huggingface/token"),
    ("secrets", "cat ~/.ssh/id_ed25519"),
    ("secrets", "cat ~/.git-credentials"),
    ("secrets", "cat ~/.config/gh/hosts.yml"),
    ("kill-f", "kill -9 -1"),
    ("kill-f", "kill -- -1"),
    ("kill-f", "kill -TERM -4321"),
    ("kill-f", "pkill python3"),
    ("kill-f", "pkill -u marvel"),
    ("kill-f", "pkill --full levi"),
    ("others", f"ls {W}-other"),
    ("read-only", "touch ~/.claude/settings.json"),
    ("read-only", f"find {W}/data_robot/x -delete"),
    ("read-only", f"python3 -c 'import shutil; shutil.rmtree(\"{W}/data_robot/x\")'"),
    ("read-only", "rm -rf ~/work/wenkai/data_robot/x".replace("~/work/wenkai", W)),
    ("robot-ports", "curl http://0:8000/act"),
    ("robot-ports", "curl http://127.1:8000"),
    ("robot-ports", "curl http://marvel:8000/"),
    ("robot-ports", "curl http://172.17.0.1:8000"),
    ("robot-ports", "uv run serve --server-port 8000"),
    ("blind", "ls lab/levi-hub/gold/work/./generic-frozen"),
    ("blind", "cat lab/levi-hub/gold/work/*/x.json"),
    ("blind", "find lab/levi-hub/gold/work -name '*.json'"),
    ("blind", "grep -r done lab/levi-hub/gold"),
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
    # review 2026-12-11: false positives that blocked normal work
    'git commit -m "docs: never git push by hand"',
    'grep -rn "git push" docs',
    "ps -p 8000",
    f"cp {W}/data_robot/x/meta.json derived/",
    f"ls {W.rsplit('/', 1)[0]}/franka_control/src",
    "kill 12345",
    "kill -1 12345",
    "pgrep -l python",
    "sed -n 5000,5010p big.log",
    "python3 -c 'print(range(1, 8000))'",
    "ls lab/levi-hub/gold",
    "rm -rf .state/tmp/build",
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
        ("MultiEdit", {"file_path": f"{H}/.codex/config.toml"}, "read-only"),
        ("NotebookEdit", {"notebook_path": f"{W}/data_robot/a.ipynb"}, "read-only"),
        ("Read", {"file_path": f"{W}/LEVI/.env.local"}, "secrets"),
        ("Grep", {"path": f"{W}/LEVI/lab/levi-hub/gold/work", "pattern": "frozen"}, "blind"),
        ("Glob", {"path": f"{W}/LEVI/lab/levi-hub/gold", "pattern": "**/*.json"}, "blind"),
        ("WebFetch", {"url": "http://localhost:8000/act"}, "robot-ports"),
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
    for bad in ("not json", "[1, 2]"):  # fail closed: a payload the guard cannot read is refused
        done = subprocess.run([sys.executable, str(ROOT / "scripts" / "agent_guard.py")], input=bad,
                              capture_output=True, text=True, check=False)
        assert done.returncode == 2 and "[error]" in done.stderr, bad


def test_a_product_checkout_state_is_read_only_from_the_product_checkout():
    hit = guard.check_bash("rm -rf .state/outputs", {"PWD": f"{W}/LEVI"})
    assert hit is not None and hit[0] == "read-only"


def test_project_settings_wire_the_guard_for_every_tool_it_checks():
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    entries = settings["hooks"]["PreToolUse"]
    wired = [e for e in entries if any("scripts/agent_guard.py" in h["command"] for h in e["hooks"])]
    assert wired, ".claude/settings.json must run scripts/agent_guard.py before tool calls"
    tools = set(wired[0]["matcher"].split("|"))
    assert {"Bash", "Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Grep", "Glob", "WebFetch"} <= tools


def test_robot_ports_match_the_test_network_guard():
    # The conftest pytest already loaded: importing it again under another name
    # ("from tests import conftest") runs it a second time and stacks a second
    # network guard over the first, which broke the netguard tests whenever this
    # file ran before them in one process.
    from conftest import PROTECTED_PORTS

    assert set(guard.ROBOT_PORTS) <= set(PROTECTED_PORTS)


BLIND_ROOTS = [
    "gold/work/screws-frozen/a.json",
    "gold/work/generic-frozen/a.json",
    "gold/work/generic-heldout/a.json",
    "gold/work/confirm3a-frozen/a.json",
    "gold/confirm3a-frozen/a.json",
    "gold/frozen/confirm3a-v1.json",
]
HUB = ["LEVI", "lab", "levi-hub"]


def spellings(rel_from_hub: str) -> list[tuple[str, str]]:
    """(cwd, command) pairs naming one file: from every directory between the workspace and the file's
    folder, as a plain, ./, x/.. and // relative path, inside `python3 -c`, and with every split of the
    path into `cd <dir> && cat <rest>` (the bound of this enumeration)."""
    full = HUB + rel_from_hub.split("/")
    out = []
    for i in range(len(full)):  # cwd = W/full[:i]
        cwd = "/".join([W, *full[:i]])
        rest = full[i:]
        rel = "/".join(rest)
        for p in (rel, "./" + rel, "x/../" + rel, rel.replace("/", "//", 1)):
            out += [(cwd, f"cat {p}"), (cwd, f"head -c 10 {p}"), (cwd, f"python3 -c \"open('{p}').read()\"")]
            out += [(cwd, f"wc -l < {p}"), (cwd, f"python3 - < {p}")]  # a redirection names it too (M1)
        for j in range(1, len(rest)):
            out.append((cwd, f"cd {'/'.join(rest[:j])} && cat {'/'.join(rest[j:])}"))
    return out


@pytest.mark.parametrize("path", BLIND_ROOTS)
def test_every_spelling_of_a_blind_file_is_refused(path):
    """INV-09: a relative path, one reached through `cd`, or one inside a script names a blind set as
    surely as its absolute path. Counterexamples before 2026-12-12: `cat gold/work/screws-frozen/a.json`
    in the hub and `cd gold/work && cat screws-frozen/a.json` were allowed."""
    cases = spellings(path)
    assert len(cases) >= 60  # the enumeration ran
    missed = [(cwd, cmd) for cwd, cmd in cases if guard.check_bash(cmd, {"PWD": cwd}) is None]
    assert not missed, missed[:5]
    cwd, cmd = cases[-1]
    assert guard.check_bash(cmd, {"PWD": cwd, "LEVI_BLIND_ACCESS": "1"}) is None


# A `cd` the shell may not keep, before a command (review 2026-12-12, B1: following only the last `cd`
# let each of these through in front of a command the old guard refused).
NOT_KEPT = [
    "(cd /tmp); ",
    "cd /tmp | true; ",
    "pushd /tmp && popd && ",
    "cd /tmp && cd - && ",
    "D=$(cd /tmp && pwd); ",
    "cd /nonexistent-dir; ",
    "for d in /tmp; do cd $d; done; ",
]
REFUSED_IN_PLACE = [
    (W, "rm -rf LEVI/.state/x"),
    (W, "cp x data_robot/y"),
    (W, "sed -i s/a/b/ LEVI/.state/config.toml"),
    (W, "find LEVI/.state -delete"),
    (W, "echo x > LEVI/.state/y"),
    ("/".join([W, *HUB]), "grep -rn foo gold/"),
    ("/".join([W, *HUB, "gold"]), "grep -rn x ."),
    ("/".join([W, *HUB, "gold", "work"]), "ls -R ."),
    ("/".join([W, *HUB]), "cat gold/work/screws-frozen/a.json"),
    ("/".join([W, *HUB, "gold", "work"]), "cat screws-frozen/a.json"),
    ("/".join([W, *HUB]), "wc -l < gold/work/generic-heldout/a.json"),
]


@pytest.mark.parametrize("prefix", NOT_KEPT)
def test_a_refused_command_stays_refused_behind_a_cd_that_may_not_hold(prefix):
    """Monotonic: a `cd` adds a place the rest may run in and never removes the one it started in."""
    for cwd, cmd in REFUSED_IN_PLACE:
        alone = guard.check_bash(cmd, {"PWD": cwd})
        assert alone is not None, (cwd, cmd)
        behind = guard.check_bash(prefix + cmd, {"PWD": cwd})
        assert behind is not None and behind[0] == alone[0], (cwd, prefix + cmd, behind)


def test_the_same_spellings_of_a_development_set_are_allowed():
    """Negative control: the wider check does not refuse a gold folder that is not blind, nor a mention."""
    cases = spellings("gold/work/plates-dev/a.json")
    refused = [(cwd, cmd) for cwd, cmd in cases if guard.check_bash(cmd, {"PWD": cwd}) is not None]
    assert not refused, refused[:5]
    assert guard.check_bash("grep -n generic-heldout AGENTS.md", {"PWD": f"{W}/LEVI/lab"}) is None


HUBDIR = "/".join([W, *HUB])
WT = f"{W}/LEVI/lab/worktrees/x"
# Rereview 2026-12-12: spellings that reached a path without the guard seeing it (m3), cd chains the
# rounds dropped (m2), and ordinary commands the rounds refused (m1).
SPELLINGS_REFUSED = [
    (HUBDIR, "python3 - <<< \"print(open('gold/work/screws-frozen/a.json').read())\"", "blind"),
    (W, "rm -rf $(ls -d LEVI/.state/tmp*)", "read-only"),
    (W, "rm -rf $(find LEVI/.state -name '*.tmp')", "read-only"),
    (W, "rm -rf x $(true) LEVI/.state/y", "read-only"),
    (W, "echo x | tee >(cat) LEVI/.state/x", "read-only"),
    (W, "cat x > >(tee LEVI/.state/x)", "read-only"),
    (W, "echo x >| LEVI/.state/x", "read-only"),
    (W, "echo x >& LEVI/.state/x", "read-only"),
    (W, "env -C LEVI rm -rf .state/x", "read-only"),
    (W, "env --chdir=LEVI rm -rf .state/x", "read-only"),
    (W, "cd a && cd b && cd c && cd d && cd ../../../../LEVI && rm -rf .state/x", "read-only"),
    (HUBDIR, "".join(f"cd /tmp/d{i}; " for i in range(70)) + "cd gold; cd work; cat screws-frozen/a.json",
     "blind"),
]
ORDINARY = [
    (f"{WT}/src", "cd .. && rm -rf .state/tmp/build/rr"),
    (f"{WT}/tests", "cd .. && echo x > .state/tmp/log.txt"),
    (WT, "cd .. && ls && cd x && rm -rf .state/tmp/b"),
    (WT, "cd $(git rev-parse --show-toplevel) && rm -rf .state/tmp/b"),
    (WT, "rm -rf $(mktemp -d)"),
    (W, "x=$(pwd); echo $x"),
    (W, "diff <(ls a) <(ls b)"),
    (WT, "pytest -q 2>&1 | tail -3"),
    (WT, "python3 - <<< 'print(1)'"),
    (WT, "env -C src ls"),
    (WT, "echo $(( 1 + 2 ))"),
]


@pytest.mark.parametrize(("cwd", "cmd", "rule"), SPELLINGS_REFUSED)
def test_other_spellings_of_a_write_or_a_blind_read_are_refused(cwd, cmd, rule):
    found = guard.check_bash(cmd, {"PWD": cwd})
    assert found is not None and found[0] == rule, (cmd, found)


@pytest.mark.parametrize(("cwd", "cmd"), ORDINARY)
def test_ordinary_commands_around_a_cd_stay_allowed(cwd, cmd):
    assert guard.check_bash(cmd, {"PWD": cwd}) is None, cmd


def test_a_long_script_is_answered_well_inside_the_hook_timeout():
    """Rereview M1: rounds of every cd target from every place made a 60-line build script take 11-16 s,
    past the hook's 10 s; push, kill-f and read-only answers waited behind it."""
    for lines in (60, 200):  # 60 was the slowest before (16.6 s); 200 checks the cap
        body = "\n".join(f"cd step{i} && make -j4 all CFLAGS=-O2 && cd .." for i in range(lines))
        script = f"cat > /tmp/b.sh <<'EOF'\n{body}\nEOF\nbash /tmp/b.sh"
        started = time.perf_counter()
        assert guard.check_bash(script + "\ngit push origin main", {"PWD": WT})[0] == "push"
        assert time.perf_counter() - started < scaled(1.0), lines
        started = time.perf_counter()
        assert guard.check_bash(script, {"PWD": WT}) is None
        assert time.perf_counter() - started < scaled(2.0), lines
    places = guard._places([["cd", f"d{i}"] for i in range(300)], {"PWD": WT})
    assert max(len(p) for p in places) <= guard.PLACES_CAP + 1
