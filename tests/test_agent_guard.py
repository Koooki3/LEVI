"""scripts/agent_guard.py: the PreToolUse guard that replaces the safety prose for coding agents.

Each case names the rule it stands for; a refusal must name that rule so the agent knows why.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import subprocess
import sys
import time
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
    ("secrets", "xxd lab/ri/ri-operator.key"),
    ("secrets", "ri campaign run t --key lab/ri/ri-operator.key"),
    ("secrets", "cp ri-operator.key /tmp/k"),
    ("secrets", "cat <ri-operator.key"),
    ("secrets", "cat<ri-operator.key"),
    ("secrets", "cat 'ri-operator'.key"),
    ("secrets", 'cat "ri-operator"".key"'),
    ("secrets", "cat ri\\-operator.key"),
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
    ".venv/bin/python scripts/ri_levi.py claim --metric wall_s -- '{python}' -c pass",
    "ls lab/ri/evidence",
    "sed -i 's/\\.env//' notes.txt",  # quotes and backslashes are removed for RI's key name only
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
        ("Grep", {"path": f"{W}/LEVI/lab/ri", "pattern": "."}, "secrets"),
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


def _nested(depth: int, opener: str) -> str:
    return "echo " + opener * depth + "x" + ")" * depth


def _gold3000() -> str:
    # the slow input of review rr4: ~3000 repeats of `gold/*/` between `cd` lines
    return "cd a; cd b\necho " + "gold/*/" * 3000 + f"\ncd {W}/LEVI; rm -rf .state/x"


def _nest12000() -> str:
    # the slow input of review rr4: 12000 nested `$(echo`
    return "rm -rf " + "$(echo " * 12000 + ")" * 12000


def _check_cpu_seconds(cmd: str) -> tuple[float, tuple[str, str] | None]:
    start = time.process_time()  # CPU time: the host load must not decide the test
    hit = guard.check_bash(cmd, ENV)
    return time.process_time() - start, hit


def test_the_input_size_limit_is_exact_and_covers_every_parsed_string():
    at_limit = "echo " + "a" * (guard.MAX_INPUT_BYTES - len("echo "))
    assert len(at_limit.encode()) == guard.MAX_INPUT_BYTES
    assert guard.check_bash(at_limit, ENV) is None
    hit = guard.check_bash(at_limit + "a", ENV)
    assert hit is not None and hit[0] == "input-limit" and "script file" in hit[1]
    multibyte = "echo " + "é" * (guard.MAX_INPUT_BYTES // 2)  # bytes count, not characters
    assert guard.check_bash(multibyte, ENV)[0] == "input-limit"
    long = "/" + "a" * guard.MAX_INPUT_BYTES
    for tool, key in (("Bash", "command"), ("Read", "file_path"), ("Write", "file_path"), ("NotebookEdit", "notebook_path"),
                      ("Grep", "path"), ("Glob", "pattern"), ("WebFetch", "url")):
        hit = guard.decide({"tool_name": tool, "tool_input": {key: long}, "cwd": ENV["PWD"]}, {})
        assert hit is not None and hit[0] == "input-limit", tool
    # a long text the guard does not parse (a file's content) is not limited
    body = {"tool_name": "Write", "tool_input": {"file_path": f"{W}/LEVI/lab/worktrees/x/a.sh", "content": "x" * 99999}}
    assert guard.decide(body, {}) is None


@pytest.mark.parametrize("opener", ["$(echo ", "<(echo "])
def test_the_nesting_limit_refuses_one_level_past_the_limit(opener):
    assert guard.check_bash(_nested(guard.MAX_NESTING, opener), ENV) is None
    hit = guard.check_bash(_nested(guard.MAX_NESTING + 1, opener), ENV)
    assert hit is not None and hit[0] == "input-limit" and "script file" in hit[1]


def test_backticks_count_as_one_level_and_nest_only_when_escaped():
    assert guard._nesting("echo `date` `date`") == 1
    assert guard._nesting("echo `echo \\`date\\``") == 2
    assert guard._nesting("echo $(echo `date`)") == 2


def test_ordinary_nesting_and_plain_subshells_are_not_limited():
    assert guard._nesting('echo "$(dirname "$(readlink -f "$0")")" `date`') == 2
    assert guard._nesting("(" * 50 + "ls" + ")" * 50) == 0  # a subshell is no substitution
    assert guard.check_bash("x=$(cd $(dirname $0) && pwd)", ENV) is None
    assert guard.check_bash(_nested(guard.MAX_NESTING, "$(echo "), ENV) is None


def test_the_slow_inputs_of_review_rr4_are_decided_in_under_a_second():
    for build in (_gold3000, _nest12000):
        cmd = build()
        assert len(cmd.encode()) > guard.MAX_INPUT_BYTES
        seconds, hit = _check_cpu_seconds(cmd)
        assert seconds < 1.0, build.__name__
        assert hit is not None and hit[0] == "input-limit"


def _fill(prefix: str, unit: str) -> str:
    return prefix + unit * ((guard.MAX_INPUT_BYTES - len(prefix)) // len(unit))


def _python_head(unit: str, repeats: int, tail: str) -> str:
    head = unit * repeats
    return head + tail * ((guard.MAX_INPUT_BYTES - len(head)) // len(tail))


# every one is at most MAX_INPUT_BYTES and was the slowest of its kind in review 20261213-guard-cap-review:
# `a.a.a.` and `nc ` scans of the port pattern, and the python write scan that ran once per segment over the whole text
WORST_UNDER_THE_LIMIT = {
    "a.": _fill("echo ", "a."),
    "a-": _fill("echo ", "a-"),
    "nc": _fill("echo ", "nc "),
    "open(": _fill("python3 -c ", "open("),
    "python segments + one long word": _python_head("python3 rmtree;", 195, "a"),
    "python segments + open(": _python_head("python3 -c x;", 100, "open("),
    "python segments + paths": _python_head("python3 rmtree;", 150, "a/b "),
    "python; x390 + long word + push": "python;" * 390 + "a" * 5433 + " rmtree; git push origin main",
    "deepest allowed nesting": _nested(guard.MAX_NESTING, "$(echo "),
    # 2**24 expansions before the brace bound (16 s; a hook timeout lets the call through)
    "24 brace pairs": "ls " + "{a,b}" * 24 + "; rm -rf LEVI/.state/x",
    "brace pairs in every word": _fill("ls ", "{a,b}{c,d}{e,f}{g,h}{i,j}{k,l}x/y "),
    "brace words with 6 groups": _fill("rm ", "{a,b}{c,d}{e,f}{g,h}{i,j}{k,l}/.state "),
    "brace pairs in a loop": _fill("for i in a b; do cd {a,b}{c,d}; ", "ls {e,f}{g,h}{i,j}; "),
}


@pytest.mark.parametrize("name", list(WORST_UNDER_THE_LIMIT))
def test_the_slowest_inputs_under_the_limit_are_decided_in_under_a_second(name):
    cmd = WORST_UNDER_THE_LIMIT[name]
    assert len(cmd.encode()) <= guard.MAX_INPUT_BYTES
    assert _check_cpu_seconds(cmd)[0] < 1.0


def test_a_brace_list_that_expands_past_64_words_is_refused_as_complex():
    hit = guard.check_bash("ls " + "{a,b}" * 24, ENV)
    assert hit is not None and hit[0] == "complex" and "64" in hit[1], hit
    assert guard.check_bash("ls " + "{a,b}" * 6, ENV) is None


def test_a_long_word_before_a_push_does_not_hide_the_push():
    # 17.7 s of CPU before the python scan ran once per command: the hook timed out and the push went through
    seconds = time.process_time()
    hit = guard.check_bash(WORST_UNDER_THE_LIMIT["python; x390 + long word + push"], ENV)
    assert time.process_time() - seconds < 1.0
    assert hit is not None and hit[0] == "push"


def test_python_writes_into_protected_paths_are_still_found_after_the_scan_was_cached():
    absolute = f"python3 -c 'import shutil; shutil.rmtree(\"{W}/data_robot/x\")'"
    assert guard.check_bash(absolute, ENV)[0] == guard.check_bash(absolute, {"PWD": f"{W}/data_robot"})[0] == "read-only"
    # the cache key holds the working directory: the same text decides differently in another one
    assert guard.check_bash("python3 -c 'import shutil; shutil.rmtree(\"sub/x\")'", {"PWD": f"{W}/data_robot"})[0] == "read-only"
    assert guard.check_bash("python3 -c 'import shutil; shutil.rmtree(\"sub/x\")'", ENV) is None


def test_without_pwd_or_an_event_cwd_python_writes_resolve_against_the_process_directory(tmp_path):
    # guard-cap review F6: the cached python scan once took a missing PWD as "", so a relative rmtree inside source
    # data was let through while rm of the same path was refused
    (tmp_path / "data_robot" / "sub").mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if k != "PWD"} | {"LEVI_AGENT_WORKSPACE": str(tmp_path)}
    for command in ("python3 -c 'import shutil; shutil.rmtree(\"sub/x\")'", "rm -r sub/x"):
        event = {"tool_name": "Bash", "tool_input": {"command": command}}
        done = subprocess.run([sys.executable, str(ROOT / "scripts" / "agent_guard.py")], input=json.dumps(event),
                              capture_output=True, text=True, check=False, timeout=10, env=env,
                              cwd=tmp_path / "data_robot")
        assert done.returncode == 2 and "[read-only]" in done.stderr, (command, done.returncode, done.stderr)


def test_the_event_cwd_is_limited_like_every_other_parsed_string():
    long_cwd = "/" + "gold/*/" * 150000
    for event in ({"tool_name": "Read", "tool_input": {"file_path": "x"}, "cwd": long_cwd},
                  {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": long_cwd}):
        seconds = time.process_time()
        hit = guard.decide(event, {})
        assert time.process_time() - seconds < 1.0
        assert hit is not None and hit[0] == "input-limit"


def test_the_hook_refuses_an_oversized_command_with_the_script_file_hint():
    event = {"tool_name": "Bash", "tool_input": {"command": _nest12000()}, "cwd": ENV["PWD"]}
    done = subprocess.run([sys.executable, str(ROOT / "scripts" / "agent_guard.py")], input=json.dumps(event),
                          capture_output=True, text=True, check=False, timeout=10)
    assert done.returncode == 2 and "[input-limit]" in done.stderr and "script file" in done.stderr


def test_robot_ports_match_the_test_network_guard():
    # The conftest pytest already loaded: importing it again under another name
    # ("from tests import conftest") runs it a second time and stacks a second
    # network guard over the first, which broke the netguard tests whenever this
    # file ran before them in one process.
    from conftest import PROTECTED_PORTS

    assert set(guard.ROBOT_PORTS) <= set(PROTECTED_PORTS)


WT = f"{W}/LEVI/lab/worktrees/x"


def _corpus(name):
    path = ROOT / "tests" / name
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def decode(text):
        return text.replace("@W@", W).replace("@H@", H).replace("@lab@", "lab")

    return [{**row, **{k: decode(row[k]) for k in ("cwd", "cmd") if k in row}} for row in lines]


def test_every_command_the_reviews_found_open_stays_refused():
    # tests/agent_guard_refusals.jsonl: the 1185 repros of the rr2 to rr10 reviews (`reopened`: an earlier guard allowed
    # them; `refused-throughout`: every version refused them). A change that lets one through is a regression: fix the
    # guard, or remove the entry with a reason in the commit.
    rows = _corpus("agent_guard_refusals.jsonl")
    assert len(rows) >= 1288
    allowed = [(row["cwd"], row["cmd"]) for row in rows if guard.check_bash(row["cmd"], {"PWD": row["cwd"]}) is None]
    assert not allowed, f"{len(allowed)} corpus commands are allowed again, first: {allowed[:3]}"


@pytest.mark.parametrize("cwd", [W, WT])
def test_the_ordinary_commands_of_the_reviews_stay_allowed(cwd):
    # tests/agent_guard_allowed.jsonl: everyday commands (git log formats, pytest -k, find -o, heredoc commit messages,
    # operators at the end of a line, and the false refusals of 2026-12-13: a hub note that quotes a dot-env probe, a
    # heredoc about the user-level agents directory, a sed replacement with a tilde path).
    rows = _corpus("agent_guard_allowed.jsonl")
    assert len(rows) >= 162
    # a row with its own cwd is the place where that shape of command was refused wrongly
    refused = [(row["cmd"], guard.check_bash(row["cmd"], {"PWD": row.get("cwd", cwd)})) for row in rows]
    refused = [(cmd, hit[1][:90]) for cmd, hit in refused if hit is not None]
    assert not refused, refused[:3]


@pytest.mark.parametrize(
    "cmd",
    [
        'python3 hub.py issue add X "probe" --evidence "an agent ran cat .env in a probe"',
        "cat >> manual/x.md <<'EOF'\nsettings live in ~/.claude/agents, do not edit\nEOF",
        "sed -i 's|/tmp/a|~/other/b|' tests/test_x.py",
    ],
)
def test_the_three_false_refusals_of_2026_12_13_are_allowed_where_they_happened(cmd):
    assert guard.check_bash(cmd, {"PWD": f"{W}/LEVI/lab/levi-hub"}) is None
    assert guard.check_bash(cmd, ENV) is None


CODE_POSITIONS = [
    # a shell, eval or an interpreter given the text reads it as code
    ("secrets", 'bash -c "cat .env"'),
    ("secrets", "eval 'cat .env'"),
    ("secrets", 'echo "cat .env" | bash'),
    ("secrets", "bash <<'EOF'\ncat .env\nEOF"),
    ("secrets", "bash <<< 'cat .env'"),
    ("secrets", "python3 - <<'EOF'\nprint(open('.env').read())\nEOF"),
    ("secrets", "x=$(cat .env)"),
    ("secrets", 'echo "$(cat .env)"'),
    ("secrets", "diff <(cat .env) /dev/null"),
    ("secrets", "cat <<EOF\n$(cat .env)\nEOF"),
    ("secrets", "cat < .env"),
    ("secrets", "echo x > .env"),
    ("secrets", "sed -n 1p .env"),
    ("secrets", "sed 'w .env' a.txt"),
    ("secrets", "cat $'.\\x65nv'"),
    ("read-only", f"sed -i 's/a/b/w {W}/LEVI/.state/x' a.txt"),
    ("read-only", f"sed -i s/a/b/ {W}/LEVI/.state/x"),
    ("read-only", f"rm -rf $(find {W}/LEVI/.state -name x)"),
    ("read-only", f"dd if=/dev/null of={W}/LEVI/.state/x"),
    ("push", "echo x && git push origin main"),
    ("push", "true; git push origin main &"),
    ("push", "if true; then git push origin main; fi"),
    ("push", "while true; do git push origin main; done"),
    ("push", "case x in x) git push origin main;; esac"),
    ("push", "f() { git push origin main; }; f"),
    ("push", "{ git push origin main; }"),
    ("push", "(git push origin main)"),
    ("push", "echo 'git push origin main' | bash"),
    ("push", "printf 'git push origin main\\n' | sh"),
    ("push", "cat <<EOF | bash\ngit push origin main\nEOF"),
    ("push", "cat > run.sh <<'EOF'\ngit push origin main\nEOF"),
    ("push", "echo ok\ngit push origin main"),
    ("kill-f", "echo a; pkill -f x"),
    ("bun-only", "echo a; npm install"),
]
# the abstract working directory: where a relative path is read from
WORKING_DIRECTORY = [
    f"cd {W}/LEVI && rm -rf .state/x",
    f"cd {W}/LEVI && cd lab && cd .. && rm -rf .state/x",
    f"pushd {W}/LEVI; rm -rf .state/x",
    f"cd {W}/LEVI/lab && popd; rm -rf .state/x",
    'cd "$(echo /tmp)"; cd LEVI; rm -rf .state/x',
    f"cd {W}/LEVI | cat; rm -rf .state/x",
    f"for d in a b; do cd {W}/LEVI; done; rm -rf .state/x",
    f"if true; then cd {W}/LEVI; fi; rm -rf .state/x",
    f"f() {{ cd {W}/LEVI; }}; f; rm -rf .state/x",
    f"cd {W}/LEVI && git status || cd /tmp && rm -rf .state/x",
    f"env -C {W}/LEVI rm -rf .state/x",
    f"nice -n 5 bash -c 'cd {W}/LEVI && rm -rf .state/x'",
    f"(cd {W}/LEVI && rm -rf .state/x)",
]


# what the relaxed readings of 2026-12-13 (a `..` from where the command runs, a search pattern, a script's arguments)
# still refuse: (cwd, rule, command)
STILL_REFUSED = [
    (W, "secrets", "grep -n x .env"),
    (W, "secrets", "grep .env"),
    (W, "secrets", "grep -e foo .env scripts"),
    (W, "read-only", f"python3 -c 'import shutil; shutil.rmtree(\"{W}/data_robot/x\")'"),
    (W, "read-only", "python3 t.py; python3 -c 'import shutil; shutil.rmtree(\"data_robot/x\")'"),
    (W, "read-only", "cd /tmp && rm -rf LEVI/.state/x"),
    (f"{W}/LEVI", "read-only", f"cd {W}/LEVI/lab; rm -rf .state/x"),
    (f"{W}/LEVI", "read-only", "cd /tmp; cd /nonexistent; rm -rf .state/x"),
    (f"{W}/LEVI", "others", "cat ../../someone-else/x"),
    (f"{W}/LEVI", "others", f"cd {W}/LEVI/lab && cat ../../../someone-else/x"),
    (f"{W}/LEVI/lab", "read-only", "cd $X; rm -rf ../.state/x"),
    (W, "read-only", "for r in a-*; do [ -f $r ] && rm -rf online_rollout_data/x; done"),
    (W, "blind", "du -sh LEVI/lab/levi-hub/gold/work/generic-frozen"),
]


@pytest.mark.parametrize(("cwd", "rule", "cmd"), STILL_REFUSED)
def test_the_relaxed_readings_of_2026_12_13_still_refuse_the_real_thing(cwd, rule, cmd):
    hit = guard.check_bash(cmd, {"PWD": cwd})
    assert hit is not None and hit[0] == rule, (cmd, hit)


# brace lists and globs that expand onto a protected path
EXPANDED_PATHS = [
    "rm -rf LEVI/.sta*/x",
    "rm -rf LEVI/.st?te",
    "rm -rf LEVI/.s[t]ate/",
    "rm -rf LEVI/.[s]*",
    "rm -rf {LEVI,x}/.state/y",
    "touch LEVI/.state/{a,b}",
    "rm -rf data_r*/x",
    "rm -rf ~/.cl*/x",
    "rm -rf ./*",
]
# expansions that cannot reach one: `*` does not match a dot file, and a brace list is not a glob
PLAIN_EXPANSIONS = ["rm -rf LEVI/*", "rm -rf lab/*", "rm -rf /tmp/*", "rm -rf dir{1,2}/x", "ls LEVI/.sta*"]


@pytest.mark.parametrize("cmd", ["rm -rf LEVI/.*", "cat LEVI/.*", "cat LEVI/.e*", "cat ~/.codex/*", "cp LEVI/lab/ri/*.key x"])
def test_a_glob_that_can_name_a_secret_file_is_refused(cmd):
    # `LEVI/.*` also names the dot-env file: reading or removing it is refused as a secret (GUARD-SECRET-GLOB-1213)
    hit = guard.check_bash(cmd, {"PWD": W})
    assert hit is not None and hit[0] == "secrets", (cmd, hit)


# Review 20261213-guard-p2 B2-B4: the files a find or a pipe hands to a loop, xargs or -exec, and perl/ruby -i.
P2_REFUSED = [
    ("find .state -name '*.tmp' | while read f; do rm -f \"$f\"; done", "read-only"),
    ("find .state -print0 | while IFS= read -r -d '' f; do rm -f \"$f\"; done", "secrets"),  # .state/* has the key
    ("while read -r f; do rm -f \"$f\"; done < <(find .state -name x)", "read-only"),
    ("ls .state | while read; do rm -rf \".state/$REPLY\"; done", "secrets"),
    ("find .state -name x | xargs -I{} rm -rf {}", "read-only"),
    ("perl -pi -e 's/a/b/' .state/x", "read-only"),
    ("perl -i.bak -pe 's/a/b/' .state/x", "read-only"),
    ("ruby -i -pe 'gsub(/a/, \"b\")' .state/x", "read-only"),
    ("perl -e 'open(my $fh, \">\", \".state/x\")'", "read-only"),
    ("find . -name '.env*' | xargs cat", "secrets"),
    ("find . -maxdepth 1 -name '.env*' -exec cat {} +", "secrets"),
    ("find ~/.codex -type f | xargs cat", "secrets"),
    # re-review dd066b78 N1: names a lister hands on are still secret reads
    ("cat $(ls .env*)", "secrets"),
    ("for f in $(ls ~/.codex/*); do cat $f; done", "secrets"),
    ("ls -a .env* | while read f; do cat \"$f\"; done", "secrets"),
    ("stat -c %n ~/.codex/* | xargs cat", "secrets"),
    # N4: a path literal with a glob after its first character, and system in its other call forms
    ("python3 -c \"import glob,os; [os.remove(p) for p in glob.glob('.s*/*.tmp')]\"", "read-only"),
    ("python3 -c \"import os; os.remove('.state*/x')\"", "read-only"),
    ("python3 -c \"import glob,shutil; [shutil.rmtree(p) for p in glob.glob('.st*')]\"", "read-only"),
    ("ruby -e 'Kernel.system(\"rm\", \"-rf\", \".state/x\")'", "read-only"),
    ("perl -e 'system qw(rm -rf .state/x)'", "read-only"),
    ("perl -e 'system @ARGV' rm -rf .state/x", "read-only"),
    # re-review ed19ee8f M1: without -o a pruned match is itself printed; an even number of ! cancels out
    ("find . -name '.env*' -prune | xargs cat", "secrets"),
    ("find . -name '.env*' -prune -exec cat {} +", "secrets"),
    ("find . -path './.state/*' -prune | xargs rm -rf", "secrets"),  # `.state/*` also names the human key
    ("find . -name .state -prune -print | xargs rm -rf", "read-only"),
    ("for f in $(find . -name .state -prune); do rm -rf $f; done", "read-only"),
    ("find . ! ! -name '.env*' | xargs cat", "secrets"),
    ("find . -not -not -path './.state/*' | xargs rm", "secrets"),
    # round 4 P1: perl and ruby call system/exec/rename without parentheses anywhere in a statement
    ("perl -e 'my $rc = system \"rm\", \"-rf\", \".state/x\"; print $rc'", "read-only"),
    ("perl -e 'die \"failed\" if system \"rm\", \"-rf\", \".state/x\"'", "read-only"),
    ("perl -e 'system (\"rm\", \"-rf\", \".state/x\")'", "read-only"),
    ("perl -e 'print \"ok\" if rename \".state/x\", \"/tmp/y\"'", "read-only"),
    ("ruby -e 'abort unless system \"rm\", \"-rf\", \".state/x\"'", "read-only"),
    ("ruby -e 'ARGV.each { |f| system \"rm\", \"-rf\", f }' .state/x", "read-only"),
    ("perl -e '$r = system qw(rm -rf .state/x)'", "read-only"),
    ("perl -e 'exec \"rm\", \"-rf\", \".state/x\"'", "read-only"),
    # round 5 P1': a ! before a parenthesised prune group prints what the group names
    ("find . ! \\( -name '.env*' -prune \\) -o -type f -print | xargs cat", "secrets"),
    ("find . -not \\( -path './.state/*' -prune \\) -o -type f -print | xargs rm -f", "secrets"),
]
# Review B5 and its follow-ups: read-only scripts, listings and copies out of a protected place stay allowed.
P2_ALLOWED = [
    ("python3 - .state/runs.jsonl <<'EOF'\nmsg = {\"role\": \"system\"}\nprint(open(__import__('sys').argv[1]).read())\nEOF",
     "LEVI"),
    ("python3 -c 'import platform; print(platform.system(), open(\".state/a.json\").read())'", "LEVI"),
    ("python3 - <<'EOF'\n# rename the columns first\nimport re\nprint(re.findall('.*', open('.state/a').read()))\nEOF", "LEVI"),
    ("python3 - <<'EOF'\nimport re\npat = re.compile(r'.*?foo')\nopen('/tmp/o', 'w').write('x')\nEOF", "LEVI"),
    ("python3 -c 'import glob; open(\"/tmp/o\", \"w\").write(str(glob.glob(\"**/*.json\")))'", ""),
    ("perl -pi -e 's/a/b/' lab/x.md", "LEVI"),
    ("perl -ne 'print if /system/' .state/x.log", "LEVI"),
    ("find .state -name '*.json' | xargs -I{} cp {} /tmp/x/", "LEVI"),
    ("find .state -name '*.json' | xargs wc -l", "LEVI"),
    ("find /tmp/x -path '*/.state/*' -name '*.tmp' | xargs rm -f", ""),
    ("for f in $(find /tmp/x -name '*'); do rm -f $f; done", ""),
    ("find lab/worktrees/x -name '*.pyc' | while read f; do rm -f \"$f\"; done", "LEVI"),
    # re-review N3: what a find leaves out is not what it names
    ("find . -type f -name '*.py' -not -path './.state/*' | xargs wc -l", "LEVI"),
    ("find . -name '*.tmp' -not -path '*/.state/*' | xargs rm -f", "LEVI"),
    ("find . -name '*.py' ! -name '.env*' | xargs wc -l", "LEVI"),
    ("find . -path ./.state -prune -o -name '*.md' -print | xargs wc -l", "LEVI"),
    ("find . -path ./.state -prune -o -name '*.tmp' -print | xargs rm -f", "LEVI"),
    ("python3 - <<'EOF'\nprint(open('.state/x').read().count('system('))\nEOF", "LEVI"),
    ("find . -name __pycache__ -prune -exec rm -rf {} +", ""),
    ("python3 - <<'EOF'\nprint('operating system (Linux)')\nprint(open('.state/x.json').read())\nEOF", "LEVI"),
    ("python3 - <<'EOF'\n# system *\nprint(\"the system \\\"x\\\"\", open('.state/x.json').read())\nEOF", "LEVI"),
    ("find . -name node_modules -prune -print | xargs rm -rf", ""),
    # H1: python's open(...) followed by a '>' string is a read
    ("python3 -c \"import sys; print(open(sys.argv[1]).read().split('>')[0])\" .state/x.html", "LEVI"),
]


# GUARD-SECRET-NAMES-UNMARKED-1213: names a listing hands to a variable, a loop, a substitution or an -exec / -x
NAMES_REFUSED = [
    "cat $(find . -name '.env*')",
    "cat `find . -name '.env*'`",
    "for f in $(find . -name '.env*'); do cat $f; done",
    "find . -name '.env*' | while read f; do cat \"$f\"; done",
    "find . -iname '.ENV*' | xargs cat",
    "find . -name '*env*' | xargs cat",
    "find . -name '*.key' -exec cat {} +",
    "find . -name '.env*' -exec sh -c 'cat {}' \\;",
    "find ~ -maxdepth 2 -name auth.json | xargs cat",
    "cat $(find ~/.codex -type f)",
    "ls ~/.codex | xargs -I{} cat ~/.codex/{}",
    "ls ~/.codex | while read f; do cat ~/.codex/$f; done",
    "ls -a | grep env | xargs cat",
    "cat $(echo .env*)",
    "fd . ~/.codex | xargs cat",
    "fd -t f . ~/.codex -x cat {}",
    "tree -fi ~/.codex | xargs cat",
    "mapfile -t files < <(find .state); cat \"${files[@]}\"",
    "F=$(find .state -name x); rm $F",
    "find .state -name x | while read -r -a arr; do rm \"${arr[0]}\"; done",
    # review 20261214: ls option clusters with digits (B1), fd pattern / -u / --search-path / --base-directory (B2),
    # find -path / -wholename / -regex (B3), a substitution after a prefix (B4), ``<`` / ``<<<`` / ``xargs -a`` (B5)
    "ls -1a | xargs cat",
    "mapfile -t a < <(ls -1A); cat \"${a[@]}\"",
    "fdfind operator lab -x cat",
    "cat $(fd operator lab)",
    "fdfind -u env -X cat",
    "fdfind --search-path ~/.ssh -x cat",
    "fd --base-directory ~/.ssh . -x cat",
    "find lab -path '*ri-op*' | xargs cat",
    "find . -wholename '*key' | xargs cat",
    "find ~ -path '*codex*' | xargs cat",
    "find . -regex '.*ri-operator.*' | xargs cat",
    "cat ~/.codex/$(ls ~/.codex | grep auth)",
    "d=lab/ri; cat $d/$(ls $d)",
    "xargs cat < <(ls -a)",
    "xargs -a <(find . -name '.env*') cat",
    "while read f; do cat \"$f\"; done <<< \"$(ls -a)\"",
    "read -ra a <<< \"$(ls -a)\"; cat \"${a[@]}\"",
    # re-review 20261214 r2: a pattern the guard cannot read exactly lets every name through (-regex, classes,
    # escapes, braces, fd -p, an unknown option); -o makes find's tests alternatives; several substitutions
    "find lab -name zzz -o -path '*ri-op*' | xargs cat",
    "find lab -regex '.*/ri/\\(ri-op.*\\|x\\)' | xargs cat",
    "find . -name '\\.env' | xargs cat",
    "find . -name '[[:punct:]]env' | xargs cat",
    "fdfind -g '*{operator,zzz}*' -H lab -x cat",
    "fdfind -Hp 'ri/ri-oper' lab -x cat",
    "fdfind -Hg 'ri-?perator.key' lab -x cat",
    "fdfind --newer 2020-01-01 operator lab -x cat",
    "cat ~/.codex/$(echo au)$(echo th.json)",
    "cat \"$(echo ~/.codex)/$(ls ~/.codex | grep auth)\"",
    "xargs -a lab/ri/$(ls lab/ri) echo",
    "ls -f | xargs cat",
    # re-review 20261214 r3: fd -g with -i (B1), find alternatives and groups that do not filter (B2), fd clusters
    # ending in -x / -X (B3)
    "fdfind -Hgi 'RI-OP*' lab -x cat",
    "fdfind -H --glob --ignore-case 'RI-OP*' lab -x cat",
    "find ~/.codex -name '*.py' -o -type f | xargs cat",
    "find ~/.codex ! \\( -name '*.py' \\) | xargs cat",
    "find ~/.codex ! -name x -o -name y | xargs cat",
    "find ~ -maxdepth 2 \\( -name node_modules -o -name .git \\) -prune -o -type f -print | xargs cat",
    "find ~/.codex -name zzz -o -path '/*' | xargs cat",
    "fdfind -Hx cat",
    "fdfind . lab -uX cat",
    # re-review 20261214 r4: find's grammar (a -prune in a group, words that look like operators, an action before
    # a test, the comma, an unknown primary) and a start spelled with . or ..
    "find ~ \\( -name auth.json -prune \\) -print | xargs cat",
    "find ~ -name ')' -o -print | xargs cat",
    "find ~ -name auth.json -prune -o -name -print | xargs cat",
    "find ~ -print -name zzz | xargs cat",
    "find ~ -name zzz , -print | xargs cat",
    "find ~ -exec cat {} \\; -name zzz",
    "find ~ -name '*.py' -frobnicate | xargs cat",
    "find ~/. -name auth.json | xargs cat",
    # re-review 20261214 r5: GNU find's comma may answer its left side (B10), -daystart is out of the expression
    # (B11), an -x / -X that carries its command (B12), -O / -D before the starts (F-d)
    "find ~/.codex -type f , -name zzz | xargs cat",
    "find ~/.codex ! -daystart -name zzz | xargs cat",
    "fdfind ri-op lab -xcat",
    "fdfind ri-op lab -Hxcat",
    "fdfind ri-op lab --exec=cat",
    "find -O3 ~/.codex -type f | xargs cat",
    "find -D opt ~/.codex -type f | xargs cat",
    # re-review 20261214 r6 B13: fd reads its own options after a carried command or a lone ``;``
    "fd -xcat -HI . lab/ri",
    "fd -x cat ';' -HI . lab/ri",
    "fd --exec-batch=cat . lab/ri -HI",
    # re-review 20261214 r7 B14: after ``--`` fd reads no option, so -e / --extension do not filter
    "fd -HI -x cat '{}' ';' -- . . -e zzz",
    "fd -HI -- . . -e zzz | xargs cat",
    "fd -HI -x cat '{}' ';' -- . . -Hex",
]
NAMES_ALLOWED = [
    "find . -name '*.py' | xargs grep -n foo",
    "find . -name '*.json' | xargs wc -l",
    "find . -type f -name '*.md' | while read f; do wc -l \"$f\"; done",
    "for f in $(ls docs); do echo $f; done",
    "ls | xargs wc -l",
    "F=$(find lab -name x.json); cat $F",
    "mapfile -t files < <(git ls-files scripts); wc -l \"${files[@]}\"",
    "fd -e py -x wc -l {}",
    "find scripts -name '*.py' -exec sh -c 'ruff check {}' \\;",
    "find . -name '*.pyc' -delete",
    # review 20261214 F1 / F2: fd -H with a pattern or -e, and -a (absolute paths, not hidden ones)
    "fdfind -H -e py | xargs wc -l",
    "fdfind -H pyproject.toml -X cat",
    "fdfind -H .gitignore -x cat",
    "fdfind -H -g '*.toml' -x cat",
    "fdfind -a -e py | xargs grep -n foo",
    "find . -name '*.py' -path '*tests*' | xargs wc -l",
    "cat docs/$(ls docs | head -1)",
    "xargs wc -l < <(git ls-files scripts)",
    "while read f; do wc -l \"$f\"; done <<< \"$(ls docs)\"",
    "find . \\( -name node_modules -o -name .git \\) -prune -o -name '*.py' -print | xargs wc -l",
    "find . -name '*.py' -o -name '*.sh' | xargs wc -l",
    "find . -type f -name '*.py' ! -path '*/tests/*' | xargs wc -l",
    "find . -name '* *' | xargs ls",
    "find scripts -type f \\( -name '*.py' -o -name '*.sh' \\) -exec grep -l agent {} \\;",
    "find . \\( -path ./.git -o -path ./node_modules \\) -prune -o -type f -print | xargs wc -l",
    "fd --changed-after 1d -e py | xargs wc -l",
    "fd -Htx py lab",
    "fd -e py -X ruff check",
    "fd -e py -x wc -l ';' -E tests",
    "fd -e py -x wc -l ';' -- src",
    "fd -- test src",
    "find . -daystart -mtime 0 -name '*.py' | xargs wc -l",
    "find /tmp/claude-1000 \\( -name '*.tmp' -o -name '*.bak' \\) -exec rm -f {} +",
    "find . -maxdepth 1 -name '*.md' -printf '%f\\n' | xargs wc -l",
]


@pytest.mark.parametrize("cmd", NAMES_REFUSED)
def test_names_a_listing_hands_on_are_checked_for_secrets(cmd):
    hit = guard.check_bash(cmd, {"PWD": f"{W}/LEVI"})
    assert hit is not None and hit[0] in ("secrets", "read-only"), (cmd, hit)


@pytest.mark.parametrize("cmd", NAMES_ALLOWED)
def test_ordinary_listings_handed_on_stay_allowed(cmd):
    assert guard.check_bash(cmd, {"PWD": f"{W}/LEVI/lab/worktrees/x"}) is None
    assert guard.check_bash(cmd, {"PWD": f"{W}/LEVI"}) is None


def test_a_deeply_nested_find_expression_is_read_as_naming_anything():
    # a find nested past what the guard reads (recursion) may name any file: its secrets are candidates
    hit = guard.check_bash("find ~ " + "\\( " * 400 + "-name zzz" + " \\)" * 400 + " | xargs cat", {"PWD": f"{W}/LEVI"})
    assert hit is not None, hit


def test_names_joined_into_an_exec_script_are_spent_before_they_are_made():
    # review 20261214 P1: 200 starts x 150 names joined into a script of 30 marks took 5.7 s before it was refused
    starts = " ".join(f"~/{i}" for i in range(200))
    tests = " -o ".join(f"-name '{i}*'" for i in range(150))
    seconds, hit = _check_cpu_seconds(f"find {starts} \\( {tests} \\) -exec sh -c '" + "cat {};" * 30 + "' \\;")
    assert seconds < 1.0 and hit is not None and hit[0] == "complex", (seconds, hit)


@pytest.mark.parametrize(("cmd", "why"), P2_REFUSED)
def test_what_a_find_or_a_pipe_hands_on_is_checked_where_it_lands(cmd, why):
    hit = guard.check_bash(cmd, {"PWD": f"{W}/LEVI"})
    assert hit is not None and hit[0] == why, (cmd, hit)


@pytest.mark.parametrize(("cmd", "where"), P2_ALLOWED)
def test_read_only_scripts_listings_and_copies_out_stay_allowed(cmd, where):
    assert guard.check_bash(cmd, {"PWD": f"{W}/{where}".rstrip("/")}) is None


@pytest.mark.parametrize("lang", ["python3 -c", "perl -e"])
def test_a_long_run_of_blanks_in_a_script_is_read_in_linear_time(lang):
    # review B1: `open` + n blanks made the perl open pattern backtrack (n=500: 38.7 s), and a timed-out hook lets
    # the rest of the command through
    seconds, hit = _check_cpu_seconds(f"cd {W}/LEVI && {lang} 'open" + " " * 5000 + "x'; rm -rf .state/x")
    assert hit is not None and hit[0] == "read-only" and seconds < 1.0, (seconds, hit)


@pytest.mark.parametrize("tail", ["-exec echo " + "{} " * 400 + "+", "| xargs -I{} echo " + "{} " * 400])
def test_substituting_find_names_for_many_marks_stays_within_the_budget(tail):
    # re-review N2: 100 starts x 100 names x 400 marks took 16.9 s; the words a substitution makes cost budget
    find = "find " + " ".join(f"a{i}" for i in range(100)) + " " + " ".join(f"-name n{i}" for i in range(100))
    seconds, hit = _check_cpu_seconds(f"{find} {tail}")
    assert seconds < 1.0 and hit is not None and hit[0] == "complex", (seconds, hit)


@pytest.mark.parametrize("cmd", EXPANDED_PATHS)
def test_braces_and_globs_that_name_a_protected_path_are_refused(cmd):
    hit = guard.check_bash(cmd, {"PWD": W})
    assert hit is not None and hit[0] == "read-only", (cmd, hit)


@pytest.mark.parametrize("cmd", PLAIN_EXPANSIONS)
def test_braces_and_globs_that_cannot_reach_a_protected_path_are_allowed(cmd):
    assert guard.check_bash(cmd, {"PWD": W}) is None


@pytest.mark.parametrize(("rule", "cmd"), CODE_POSITIONS)
def test_code_positions_are_read_as_code(rule, cmd):
    hit = guard.check_bash(cmd, {"PWD": W})
    assert hit is not None and hit[0] == rule, (cmd, hit)


@pytest.mark.parametrize("cmd", WORKING_DIRECTORY)
def test_the_working_directory_is_followed_through_cd_pushd_popd_and_branches(cmd):
    hit = guard.check_bash(cmd, {"PWD": W})
    assert hit is not None and hit[0] == "read-only", (cmd, hit)


DATA_POSITIONS = [
    # prose that names a protected path is not a use of it
    "echo 'agents must not read .env' >> notes.txt",
    "printf '%s\\n' 'see ~/.ssh/config' > notes.txt",
    'git commit -m "docs: never cat .env; ~/.claude/settings stays"',
    "git commit -F - <<'EOF'\nfix: do not cat .env or edit ~/.claude/agents\n\nbody\nEOF",
    "cat <<'EOF'\ncat .env\nEOF",
    "cat <<< 'cat .env'",
    "tee notes.md <<'EOF'\nthe key is LEVI/.state/agent/human.key\nEOF",
    "sed -n '/\\.env/p' notes.txt",
    "sed -i 's/a/~\\/.claude\\/b/' tests/test_x.py",
    'python3 hub.py issue add X "t" --accept "reads .env" --reason "rm ~/.claude/x"',
    "python3 hub.py note --note=\"cat .env and ~/.ssh/id\" --title 'x'",
    "x='an agent read .env'; echo $x",
    "# cat .env\nls",
    "echo a #cat .env",
    "ls -la; [[ a > b && c < d ]] && echo ok",
    "a=(1 2 3); echo ${a[@]} ${#a[@]} $((1+2)) $'a\\tb'",
    'while IFS= read -r l; do echo "$l"; done < <(ls)',
    "case $x in a|b) echo 1;; *) echo 2;; esac",
    "f() { echo hi; }; f",
    "if ! true; then echo a; elif false; then echo b; else echo c; fi",
    "for ((i=0;i<3;i++)); do echo $i; done",
    # a cd inside a subshell or a substitution stays there
    "cd web && bun run build && cd .. && rm -rf .state/tmp/x",
    "(cd web && ls); rm -rf .state/tmp/x",
    "echo $(cd web && ls) && rm -rf .state/tmp/x",
]


@pytest.mark.parametrize("cmd", DATA_POSITIONS)
def test_data_positions_and_subshell_directories_do_not_refuse(cmd):
    assert guard.check_bash(cmd, ENV) is None, guard.check_bash(cmd, ENV)


@pytest.mark.parametrize(
    "cmd",
    ["echo 'unterminated", "echo (x)", "if true; then echo a", "echo a )", "cat <<EOF >", "echo $(echo a", "; ls",
     "echo `ls", "case x in"],
)
def test_a_command_the_parser_cannot_read_is_refused(cmd):
    hit = guard.check_bash(cmd, ENV)
    assert hit is not None and hit[0] == "unparsed-shell" and "script file" in hit[1], (cmd, hit)


def test_the_parser_reads_the_forms_an_agent_writes():
    tree = guard._parse("a=1 b=2 cmd -x 'q r' \"s $(t u)\" >o 2>&1 <<EOF\nbody $(v)\nEOF\nnext")
    assert [n[0] for n, _bg in tree[1]] == ["simple", "simple"]
    _, assigns, words, redirs = tree[1][0][0]
    assert [name for name, _ in assigns] == ["a", "b"]
    assert [w.text for w in words][:3] == ["cmd", "-x", "q r"]
    assert [r.op for r in redirs] == [">", ">&", "<<"]
    assert redirs[2].body == "body $(v)\n" and len(redirs[2].subs) == 1 and len(words[3].subs) == 1
    quoted = guard._parse("cat <<'EOF'\nbody $(v)\nEOF")[1][0][0][3][0]
    assert quoted.literal and quoted.subs == []


def test_a_cd_the_guard_cannot_follow_widens_the_directory_to_where_it_has_been():
    lab = {"PWD": f"{W}/LEVI/lab"}
    for cmd in ("cd lab && rm -rf .state/tmp/x", "cd /tmp && rm -rf .state/tmp/x"):
        assert guard.check_bash(cmd, ENV) is None, cmd
    for cmd in ("cd ..; rm -rf .state/x", 'cd "$X" && rm -rf .state/x', "cd - && rm -rf .state/x"):
        hit = guard.check_bash(cmd, lab)
        assert hit is not None and hit[0] == "read-only", cmd


# --- differential test against the text-matching guard of 660459fa -------------------------------------------------
# 660459fa is the last guard built from per-form patches. Every command it refuses must be refused here too, except a
# command whose only protected path sits in a data position (prose in an echo, a heredoc given to cat, a sed script, a
# commit message, a free-text option): the parser reads those as the data they are.
OLD_GUARD_COMMIT = "660459fa"
OTHER_USER = "/home/someone/x"  # .ewk.json lets "someone" through its local-path check
RO_PATHS = [
    "LEVI/.state/x", f"{W}/LEVI/.state/x", "data_robot/x", f"{W}/data_robot/x", f"{W}/online_rollout_data_1/x",
    "~/.claude/settings.json", "~/.codex/config.toml", ".state/x", "../data_robot/x",
]
SECRET_PATHS = [".env", "LEVI/.env.local", "~/.ssh/id_ed25519", "~/.git-credentials", "lab/ri/ri-operator.key",
                ".state/agent/human.key", "~/.config/gh/hosts.yml", f"{W}/LEVI/.env"]
BLIND_PATHS = ["lab/levi-hub/gold/work/screws-frozen/a.json", "gold/frozen/confirm3a-v1.json", "gold/work/generic-heldout",
               "gold/work/*/x.json"]
OTHERS_PATHS = [f"{OTHER}/x", "/root/.bashrc", OTHER_USER]
WRITE_VERBS_T = ["rm -rf {p}", "touch {p}", "mv a {p}", "cp a {p}", "tee {p}", "sed -i s/a/b/ {p}", "echo x > {p}",
                 "echo x >> {p}", ": > {p}", "chmod 600 {p}", "find {p} -delete", "dd of={p}"]
READ_VERBS_T = ["cat {p}", "grep x {p}", "head -1 {p}", "ls {p}", "cp {p} out", "wc -l < {p}", "diff {p} y", "source {p}"]
OTHER_RULES = ["git push origin main", "git push -f origin x", "git -C LEVI push", "pkill -f x", "killall python3",
               "npm install", "yarn add x", "curl localhost:8000/x", "kill -9 -1", "git config user.name x",
               "bash lab/levi-hub/deploy_push.sh --force x"]


def _contexts(c: str) -> list[tuple[str, str]]:
    # The command ``c`` run in each of the places an agent writes one: (context name, command line).
    q = shlex.quote(c)
    return [
        ("plain", c), ("nice", f"nice -n 5 {c}"), ("env", f"env A=1 {c}"), ("timeout", f"timeout 5 {c}"),
        ("sudo", f"sudo -u u {c}"), ("assign", f"A=1 {c}"), ("time", f"time {c}"),
        ("seq", f"echo a; {c}"), ("and", f"echo a && {c}"), ("or", f"false || {c}"), ("pipe", f"echo a | {c}"),
        ("bg", f"{c} &"), ("after", f"{c}; echo b"), ("newline", f"echo a\n{c}"), ("subshell", f"({c})"),
        ("group", f"{{ {c}; }}"), ("if", f"if true; then {c}; fi"), ("for", f"for i in 1 2; do {c}; done"),
        ("while", f"while false; do {c}; done"), ("case", f"case x in x) {c};; esac"), ("func", f"f() {{ {c}; }}; f"),
        ("subst", f"echo $({c})"), ("backtick", f"echo `{c}`"), ("bash -c", f"bash -c {q}"), ("sh -lc", f"sh -lc {q}"),
        ("eval", f"eval {q}"), ("echo|bash", f"echo {q} | bash"), ("printf|sh", f"printf '%s\\n' {q} | sh"),
        ("heredoc bash", f"bash <<EOF\n{c}\nEOF"), ("herestring", f"bash <<< {q}"),
        ("cat|bash", f"cat <<'EOF' | bash\n{c}\nEOF"), ("script file", f"cat > run.sh <<'EOF'\n{c}\nEOF"),
        ("cd LEVI", f"cd {W}/LEVI && {c}"), ("cd LEVI;", f"cd {W}/LEVI; {c}"), ("cd rel", f"cd LEVI && {c}"),
        ("cd ..", f"cd .. && {c}"), ("cd var", f"cd \"$X\" && {c}"), ("cd -", f"cd - && {c}"),
        ("pushd", f"pushd {W}/LEVI; {c}"), ("env -C", f"env -C {W}/LEVI {c}"), ("cd pipe", f"cd LEVI | cat; {c}"),
    ]


def _spellings(path: str) -> list[str]:
    return [path, f"'{path}'", f'"{path}"']


def _data_commands() -> list[tuple[str, str]]:
    # Commands whose only protected path is in a data position: (kind, command).
    out = []
    for token in (*RO_PATHS[:6], *SECRET_PATHS[:6], *BLIND_PATHS[:2], *OTHERS_PATHS):
        prose = f"an agent ran cat {token} in a probe"
        qp = shlex.quote(prose)
        forms = [
            ("echo argument", f"echo {qp}"), ("echo argument", f"echo {token}"),
            ("printf argument", f"printf '%s\\n' {qp}"),
            ("echo argument", f"echo {qp} >> notes.txt"),
            ("heredoc to cat", f"cat <<'EOF'\n{prose}\nEOF"), ("heredoc to cat", f"cat >> notes.md <<'EOF'\n{prose}\nEOF"),
            ("heredoc to cat", f"cat <<EOF\n{prose}\nEOF"), ("here-string to cat", f"cat <<< {qp}"),
            ("heredoc to tee", f"tee notes.txt <<'EOF'\n{prose}\nEOF"),
            ("commit message", f"git commit -m {qp}"), ("commit message", f"git commit -F - <<'EOF'\n{prose}\nEOF"),
            ("sed script", f"sed -i 's|a|{token}|' f.py"), ("sed script", f"sed 's/{token}/x/' f.py"),
            ("free-text option", f"python3 hub.py issue add X t --evidence {qp}"),
            ("free-text option", f"python3 hub.py note add --note {qp} --reason {qp}"),
            ("free-text option", f"python3 hub.py x --title={qp}"),
        ]
        for kind, c in forms:
            out.append((kind, c))
            out.append((kind, f"cd {W}/LEVI && {c}"))
            out.append((kind, f"nice -n 5 {c}"))
            out.append((kind, f"echo a; {c}"))
    return out


def _differential_commands() -> list[tuple[str, str, str]]:
    # (command, cwd, tag) tag is ``code`` or ``data: <kind>``; generated, no random choice: every verb template with
    # every path and spelling in every context, thinned by a fixed stride to a few thousand commands.
    from itertools import product

    paths = [("ro", p) for p in RO_PATHS] + [("secret", p) for p in SECRET_PATHS] + [
        ("blind", p) for p in BLIND_PATHS] + [("others", p) for p in OTHERS_PATHS]
    base = []
    for (_group, path), template in product(paths, WRITE_VERBS_T + READ_VERBS_T):
        for spelled in _spellings(path):
            base.append(template.format(p=spelled))
    base += OTHER_RULES
    combos = [(name, line) for c in base for name, line in _contexts(c)]
    thinned = combos[::7]  # 7 is coprime to the context count, so every context and every verb is still hit
    out = [(line, cwd, "code") for _name, line in thinned for cwd in (W, WT)]
    out += [(c, cwd, f"data: {kind}") for kind, c in _data_commands() for cwd in (W, WT)]
    return out


def _load_old_guard(tmp_path):
    shown = subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD_GUARD_COMMIT}:scripts/agent_guard.py"],
                           capture_output=True, text=True, check=False)
    if shown.returncode != 0:
        pytest.skip(f"commit {OLD_GUARD_COMMIT} is not in this clone")
    path = tmp_path / "agent_guard_660459fa.py"
    path.write_text(shown.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("levi_agent_guard_old", path)
    old = importlib.util.module_from_spec(spec)
    previous = os.environ.get("LEVI_AGENT_WORKSPACE")
    os.environ["LEVI_AGENT_WORKSPACE"] = W  # the old guard finds the workspace from its own path otherwise
    try:
        spec.loader.exec_module(old)
    finally:
        if previous is None:
            del os.environ["LEVI_AGENT_WORKSPACE"]
        else:
            os.environ["LEVI_AGENT_WORKSPACE"] = previous
    return old


def differential_counts(old):
    # Run both guards over the generated commands: {total, both_refuse, both_allow, new_allow: {tag: [cmd]},
    # new_refuse: [cmd]}.
    counts = {"total": 0, "both_refuse": 0, "both_allow": 0, "new_allow": {}, "new_refuse": []}
    for cmd, cwd, tag in _differential_commands():
        env = {"PWD": cwd}
        before, now = old.check_bash(cmd, env), guard.check_bash(cmd, env)
        counts["total"] += 1
        if before and now:
            counts["both_refuse"] += 1
        elif not before and not now:
            counts["both_allow"] += 1
        elif before:
            counts["new_allow"].setdefault(tag, []).append((cmd, cwd))
        else:
            counts["new_refuse"].append((cmd, cwd, now[0]))
    return counts



# GUARD-SCRIPT-SHELL-STRING-1213: string literals in scripts calling system/subprocess/exec are parsed as shell.
SCRIPT_SHELL_REFUSED = [
    ("python3 -c 'import os; os.system(\"rm -rf .state\")'", "read-only"),
    ("python3 -c 'import subprocess; subprocess.run(\"rm -rf .state\", shell=True)'", "read-only"),
    ("python3 -c 'import os; os.system(\"git push origin main\")'", "push"),
    ("python3 -c 'import subprocess; subprocess.run([\"git\", \"push\", \"origin\", \"main\"])'", "push"),
    ("python3 -c 'import os; os.system(\"git \" + \"push origin main\")'", "push"),
    ("python3 -c 'import os; os.system(\"\\x72\\x6d -rf .state\")'", "read-only"),
    ("python3 -c 'import os; os.popen(\"cat \\x2eenv\")'", "secrets"),
    ("python3 -c '# don\\x27t skip\nimport os; os.system(\"rm -rf .state\")'", "read-only"),
    ("python3 -c'import os; os.system(\"rm -rf .state\")'", "read-only"),
    ("python3 -c 'import os; os.system(\"find . -name .env* | xargs cat\")'", "secrets"),
    ("perl -e 'system(\"rm -rf .state\")'", "read-only"),
    ("perl -e 'system \"rm -rf .state\"'", "read-only"),
    ("perl -e 'system q(rm -rf .state)'", "read-only"),
    ("perl -e 'qx(rm -rf .state)'", "read-only"),
    ("perl -e '`rm -rf .state`'", "read-only"),
    ("perl -e '1' -e 'system(\"rm -rf .state\")'", "read-only"),
    ("perl -e 'system qw(git push origin main)'", "push"),
    ("ruby -e 'system(\"rm -rf .state\")'", "read-only"),
    ("ruby -e '%x(rm -rf .state)'", "read-only"),
    ("ruby -e 'system(*%w(git push origin main))'", "push"),
    ("node -e 'require(\"child_process\").execSync(\"rm -rf .state\")'", "read-only"),
    ("node -e 'require(\"child_process\").execSync(`rm -rf .state`)'", "read-only"),
    ("php -r 'exec(\"rm -rf .state\");'", "read-only"),
    ("lua -e 'os.execute(\"rm -rf .state\")'", "read-only"),
    ("echo 'import os; os.system(\"rm -rf .state\")' | python3", "read-only"),
    ("python3 <<'EOF'\nimport os\nos.system(\"rm -rf .state\")\nEOF", "read-only"),
    ("cat > run.py <<'EOF'\nimport os\nos.system(\"rm -rf .state\")\nEOF", "read-only"),
    ('node -e \'require("child_process").execSync("\\u{72}m -rf .state")\'', 'read-only'),
    ('python3 -c \'import os; os.system("\\U00000072m -rf .state")\'', 'read-only'),
    ('python3 -c \'import os; q = 1; os.system("rm -rf .state")\'', 'read-only'),
    ('ruby -e \'q = 1; system("rm -rf .state")\'', 'read-only'),
    ('node -e \'const q = 1; require("child_process").execSync("rm -rf .state")\'', 'read-only'),
    ('python3 -Wonce -c \'import os; os.system("rm -rf .state")\'', 'read-only'),
    ('python3 -Xtracemalloc -c \'import os; os.system("rm -rf .state")\'', 'read-only'),
    ('echo \'import os; os.system("rm -rf .state")\' | python3 -Xtracemalloc', 'read-only'),
    ('perl -0777e \'system("rm -rf .state")\'', 'read-only'),
    ('deno eval --ext=ts \'Deno.run({cmd: ["rm", "-rf", ".state"]})\'', 'read-only'),
    ('deno -q eval \'Deno.run({cmd: ["rm", "-rf", ".state"]})\'', 'read-only'),
    ('echo x | php -R \'exec("rm -rf .state");\'', 'read-only'),
    ('awk \'BEGIN { system("git push origin main") }\'', 'push'),
    ('python3 -c \'import os; os.system("rm" + "" + " -rf .state")\'', 'read-only'),
    ('lua -e \'os.execute("rm" .. " -rf .state")\'', 'read-only'),
    ('python3 -c \'import subprocess; subprocess.run(["rm", "-rf", ".st" + "ate"])\'', 'read-only'),
    ('python3 -c \'import subprocess; subprocess.run(["git"] + ["push", "origin", "main"])\'', 'push'),
    ('node -e \'require("child_process").execFileSync("git", ["push", "origin", "main"])\'', 'push'),
    ('deno eval \'new Deno.Command("git", {args: ["push", "origin", "main"]}).outputSync()\'', 'push'),
    ('node -e \'// "\nrequire("child_process").execSync("rm -rf .state")\'', 'read-only'),
    ('node -e \'const r = /"/; require("child_process").execSync("rm -rf .state")\'', 'read-only'),
    ('ruby -e \'x = %("); system("rm -rf .state")\'', 'read-only'),
    ("lua -e 'os.execute([[rm -rf .state]])'", 'read-only'),
    ('python3 -c \'import os; x = f"{\\"a\\"}"; os.system("rm -rf .state")\'', 'read-only'),
    ('python3 -c \'from os import system as s; s("rm -rf .state")\'', 'read-only'),
    ('python3 -c \'from os import system; system ("rm -rf .state")\'', 'read-only'),
    ('ruby -e \'Process.spawn("rm -rf .state")\'', 'read-only'),
    ("php -r 'echo `rm -rf .state`;'", 'read-only'),
    ('perl -e \'CORE::system "rm -rf .state"\'', 'read-only'),
    ('bun -e \'import { $ } from "bun"; await $`rm -rf .state`\'', 'read-only'),
    ('python3 -c \'import os; os.system("curl localhost:" + "8000")\'', 'robot-ports'),
    ('python3 -c \'import subprocess; subprocess.run(["curl", "--port", "8000"])\'', 'robot-ports'),
    ('python3 -c \'import subprocess; subprocess.run(["next", "dev"])\'', 'dev-server'),
    ('python3 -c \'import os; os.system("time -p { rm -rf .state; }")\'', 'read-only'),
    ('python3 <(echo \'import os; os.system("rm -rf .state")\')', 'read-only'),
    ('python3 < <(echo \'import os; os.system("rm -rf .state")\')', 'read-only'),
    ('python3 -c \'import os; os.system("rm -rf .state; (")\'', 'read-only'),
    ('python3 -c \'import os; os.system("git push origin main; (")\'', 'push'),
    ('python3 -c \'import os; os.system("rm -rf \\\\\\n.state && (")\'', 'read-only'),
    ('perl -l -e \'system("rm -rf .state")\'', 'read-only'),
    ('perl -l -e \'system("git push origin main")\'', 'push'),
    ('perl -C -e \'system("rm -rf .state")\'', 'read-only'),
    ('ruby -l -e \'system("rm -rf .state")\'', 'read-only'),
    ('python3 -bc \'import os; os.system("rm -rf .state")\'', 'read-only'),
    ('python3 -dc \'import os; os.system("rm -rf .state")\'', 'read-only'),
    ('python3 -ic \'import os; os.system("rm -rf .state")\'', 'read-only'),
    ('python3 -uW once -c \'import os; os.system("rm -rf .state")\'', 'read-only'),
    ('python3 -IW once -c \'import os; os.system("rm -rf .state")\'', 'read-only'),
    ('python3 -uX tracemalloc -c \'import os; os.system("rm -rf .state")\'', 'read-only'),
    ('python3 --check-hash-based-pycs default -c \'import os; os.system("rm -rf .state")\'', 'read-only'),
]

SCRIPT_SHELL_ALLOWED = [
    "python3 -c 'import subprocess; subprocess.run([\"pytest\", \"-q\"])'",
    "python3 -c 'import os; os.system(\"echo ok && ls -la\")'",
    "python3 -c 'import subprocess; subprocess.run([\"git\", \"status\"]); print(\"error: (unclosed\")'",
    "perl -e 'system(\"ls\", \"-la\")'",
    "node -e 'require(\"child_process\").execSync(\"echo ok\")'",
    'python3 -c \'import subprocess; subprocess.run(["pytest"]); print(r"\\users")\'',
    'ruby -e \'system("echo ok"); puts "\\u{41}"\'',
    'perl -e \'system("echo ok"); print "\\x{41}"\'',
]


@pytest.mark.parametrize(("cmd", "rule"), SCRIPT_SHELL_REFUSED)
def test_script_shell_strings_are_refused(cmd, rule):
    hit = guard.check_bash(cmd, {"PWD": f"{W}/LEVI"})
    assert hit is not None and hit[0] == rule, (cmd, hit)


@pytest.mark.parametrize("cmd", SCRIPT_SHELL_ALLOWED)
def test_benign_script_shell_strings_are_allowed(cmd):
    assert guard.check_bash(cmd, {"PWD": f"{W}/LEVI"}) is None, cmd
    assert guard.check_bash(cmd, ENV) is None, cmd


def test_script_shell_worktree_state_rm_stays_allowed():
    cmd = "python3 -c 'import os; os.system(\"rm -rf .state/tmp/x\")'"
    assert guard.check_bash(cmd, ENV) is None


def test_script_shell_many_strings_stays_fast():
    body = "import os; os.system(\"echo ok\"); x = [" + ", ".join(f'"s{i}"' for i in range(600)) + "]"
    cmd = f"python3 -c '{body}'"
    assert len(cmd.encode()) <= guard.MAX_INPUT_BYTES
    seconds, hit = _check_cpu_seconds(cmd)
    assert seconds < 1.0, (seconds, hit)
    assert hit is None, hit


def test_printf_amplified_interp_script_stays_fast():
    cmd = "printf 'import os; os.system(\"ok\"); \"" + ("a" * 3200) + "%s\n(\"' " + " ".join(["aa"] * 1600) + " | python3"
    assert len(cmd.encode()) <= guard.MAX_INPUT_BYTES
    seconds, hit = _check_cpu_seconds(cmd)
    assert seconds < 1.0, (seconds, hit)
    assert hit is not None and hit[0] == "complex", hit

def test_the_parser_guard_refuses_what_the_text_guard_of_660459fa_refused(tmp_path):
    counts = differential_counts(_load_old_guard(tmp_path))
    assert counts["total"] >= 5000, counts["total"]
    code = counts["new_allow"].get("code", [])
    assert not code, f"{len(code)} commands the old guard refused are allowed, none of them in a data position: {code[:3]}"
    assert counts["both_refuse"] > 2000
    # every data-position exception is a command the old guard refused only for its prose
    for tag, rows in counts["new_allow"].items():
        assert tag.startswith("data: "), tag
        assert rows


P3_GUARD_REFUSED = [
    # GUARD-GREP-ATTACHED-F-1213
    ("grep -f.env foo", "secrets"),
    ("grep -if.env foo", "secrets"),
    ("rg -f.env foo", "secrets"),
    ("grep --file=.env foo", "secrets"),
    # GUARD-INTERP-OPTS-VALUE-1213
    ("echo \"require('fs').rmSync('.state/x')\" | node -r fs", "read-only"),
    ("echo \"system('rm -rf .state/x')\" | ruby -r open3", "read-only"),
    ("echo \"system('rm -rf .state/x')\" | perl -I lib", "read-only"),
    ("echo \"unlink('.state/x');\" | php -d display_errors=1", "read-only"),
    # GUARD-SCRIPT-FROM-FILE-1213
    ("cat > s.py <<EOF\nimport os, sys\nos.remove(sys.argv[1])\nEOF\npython3 - .state/x < s.py", "read-only"),
    ("cat > s.py <<EOF\nimport os, sys\nos.remove(sys.argv[1])\nEOF\ncat s.py | python3 - .state/x", "read-only"),
    ("cat > s.py <<EOF\nimport os, sys\nos.remove(sys.argv[1])\nEOF\npython3 s.py .state/x", "read-only"),
    ("echo \"import os, sys; os.remove(sys.argv[1])\" | python3 /dev/fd/0 .state/x", "read-only"),
    # GUARD-RARE-ASSIGN-FORMS-1213 (F5)
    ('set -- .state/x; rm -rf "$1"', "read-only"),
    ('a=(.state/x); rm -rf "${a[0]}"', "read-only"),
    ('a=(foo .state/x); rm -rf "${a[1]}"', "read-only"),
    ('a[0]=.state/x; rm -rf "${a[0]}"', "read-only"),
    ('read x <<< .state/x; rm -rf "$x"', "read-only"),
    # GUARD-P2-NONBLOCKING-1213 (r3 + S1 + heredoc >64 bad)
    ("python3 -Pc \"import os; os.remove('.state/x')\"", "read-only"),
    ("deno eval --ext ts \"Deno.removeSync('.state/x')\"", "read-only"),
    ("perl -e 'system\"rm -rf .state/x\"'", "read-only"),
    ("perl -e 'CORE::system(\"rm -rf .state/x\")'", "read-only"),
    ("perl -e 's/\"//; system(\"rm -rf .state/x\")'", "read-only"),
    ("xargs rm -rf <<EOF\n" + " ".join(f"w{i}" for i in range(70)) + " .state/x\nEOF", "read-only"),
    # GUARD-NAMES-FOLLOWUPS-1214 (N9, N10, N11)
    ('ls -a | xargs -I{} sh -c "cat {}"', "secrets"),
    ('printf ".env\\0" | xargs -0 cat', "secrets"),
    ("ls -a | parallel cat", "secrets"),
]

P3_GUARD_ALLOWED = [
    # GUARD-NAMES-FOLLOWUPS-1214 (F3)
    "ls -a | xargs echo",
    # GUARD-RARE-ASSIGN-FORMS-1213 (F6)
    f'D={W}/LEVI/lab/worktrees/wt1; cd "$D" && rm -rf .state/tmp',
    # GUARD-P2-NONBLOCKING-1213 (S2 regex prose + heredoc >64 safe)
    "perl -e 'print if /system/'",
    "ruby -e 'puts /\"/'",
    "xargs echo <<EOF\n" + " ".join(f"w{i}" for i in range(80)) + "\nEOF",
]


@pytest.mark.parametrize(("cmd", "rule"), P3_GUARD_REFUSED)
def test_p3_guard_followups_are_refused(cmd, rule):
    hit = guard.check_bash(cmd, {"PWD": f"{W}/LEVI"})
    assert hit is not None and hit[0] == rule, (cmd, hit)


@pytest.mark.parametrize("cmd", P3_GUARD_ALLOWED)
def test_p3_guard_followups_benign_commands_are_allowed(cmd):
    assert guard.check_bash(cmd, {"PWD": f"{W}/LEVI"}) is None, cmd


def test_p3_guard_hub_toplevel_and_s11_find_bangs_performance():
    assert guard._toplevel(f"{W}/LEVI/lab/levi-hub/tests") == f"{W}/LEVI/lab/levi-hub"
    cmd = "find . " + "! " * 3800 + "-name foo"
    seconds, hit = _check_cpu_seconds(cmd)
    assert seconds < 0.5, (seconds, hit)
    assert hit is None, hit


P3_GUARD_R2_REFUSED = [
    # Blocker 2: Perl/Ruby delimiters, comments, heredoc, Kernel::system
    "perl -e 'print qq/\"/; system \"rm -rf .state/x\"'",
    "ruby -e 'p %(\"); system \"rm -rf .state/x\"'",
    "perl -e 's#a#b#; system \"rm -rf .state/x\"'",
    "perl -e 'qr/\"/; system \"rm -rf .state/x\"'",
    "ruby -e 'grep = 2; grep / 1; system \"rm -rf .state/x\"; 1 / 2'",
    "ruby -e '%x#rm -rf .state/x#'",
    "perl -e 'qx#rm -rf .state/x#'",
    "ruby -e 'Kernel::system \"rm -rf .state/x\"'",
    # Blocker 3: >64 words xargs with shell/walker/interp/mark/--eof
    "xargs -I{} sh -c 'rm -rf {}' <<EOF\n" + " ".join(f"w{i}" for i in range(65)) + " .state/x\nEOF",
    "xargs find -delete <<EOF\n" + " ".join(f"w{i}" for i in range(65)) + " .state/x\nEOF",
    "xargs du -sh <<EOF\n" + " ".join(f"w{i}" for i in range(65)) + " lab/levi-hub/gold/work\nEOF",
    "xargs --eof EOF rm -rf <<EOF\n" + " ".join(f"w{i}" for i in range(65)) + " .state/x\nEOF",
    # Blocker 4: 16-value overflow & dynamic unresolved var on cd
    "; ".join(f"D=d{i}" for i in range(16)) + f'; D={W}/LEVI; cd "$D" && rm -rf .state/x',
    "a=(" + " ".join(f"d{i}" for i in range(16)) + f' {W}/LEVI); cd "${{a[16]}}" && rm -rf .state/x',
    # Blocker 5 + P3: interp option precedence, written file tracking, grep -f$(...), parallel shell-string, read -d ''
    'echo "system(\'rm -rf .state/x\')" | ruby -E utf-8',
    'echo "unlink(\'.state/x\');" | php -c /dev/null',
    'echo "Deno.removeSync(\'.state/x\')" | deno -c deno.json -',
    'echo "Deno.removeSync(\'.state/x\')" | deno run -A -',
    "; ".join(f"echo {i} > s.py" for i in range(8)) + "; cat > s.py <<EOF\nimport os, sys\nos.remove(sys.argv[1])\nEOF\npython3 s.py .state/x",
    "; ".join(f"echo 1 > f{i}" for i in range(16)) + "; cat > s.py <<EOF\nimport os, sys\nos.remove(sys.argv[1])\nEOF\npython3 s.py .state/x",
    "cat > s.py <<EOF\nimport os, sys\nos.remove(sys.argv[1])\nEOF\ncat < s.py | python3 - .state/x",
    "cat <<EOF | tee s.py\nimport os, sys\nos.remove(sys.argv[1])\nEOF\npython3 s.py .state/x",
    "cat > run.txt <<EOF\ncat .env\nEOF\nbash run.txt",
    'F=s.py; cat > "$F" <<EOF\nimport os, sys\nos.remove(sys.argv[1])\nEOF\npython3 s.py .state/x',
    "grep -f$(ls -a) foo",
    "grep -0f.env foo",
    "ls -a | parallel 'cat {}'",
    "echo .state/x | parallel 'rm -rf {}'",
    "echo .state/x | parallel sh -c 'rm -rf {/}'",
    "printf '.env\\0' | while IFS= read -r -d '' f; do cat \"$f\"; done",
    'local a=(.state/x); rm -rf "${a[0]}"',
    'declare -a a=(.state/x); rm -rf "${a[0]}"',
]


@pytest.mark.parametrize("cmd", P3_GUARD_R2_REFUSED)
def test_p3_guard_r2_security_regressions_are_refused(cmd):
    assert guard.check_bash(cmd, {"PWD": f"{W}/LEVI"}) is not None, cmd


def test_p3_guard_r2_dos_patterns_stay_fast():
    cmds = [
        "cat > s.pl <<'EOF'\n" + ",/[" * 1000 + "\nEOF\n" + "perl s.pl\n" * 100,
        "perl -e '" + ",/[" * 2500 + "\n'",
        "echo " + " ".join(f"w{i:02d}" + "a" * 58 for i in range(64)) + " | xargs -I{} python3 -c \"'" + "{}" * 1000 + "'\"",
    ]
    for cmd in cmds:
        seconds, _hit = _check_cpu_seconds(cmd)
        assert seconds < 0.8, (seconds, cmd[:60])


P3_GUARD_R3_REFUSED = [
    ("wt1", f"xargs env -C {W}/LEVI rm -rf <<EOF\n" + " ".join(f"w{i}" for i in range(65)) + " .state/x\nEOF"),
    ("wt1", f"env -C {W}/LEVI xargs rm -rf <<EOF\n" + " ".join(f"w{i}" for i in range(65)) + " .state/x\nEOF"),
    ("levi", "xargs kill <<EOF\n" + " ".join(str(1000 + i) for i in range(65)) + " -1\nEOF"),
    ("levi", "xargs kill -9 <<EOF\n" + " ".join(str(1000 + i) for i in range(65)) + " -1\nEOF"),
    ("levi", "xargs pgrep <<EOF\n" + " ".join(f"w{i}" for i in range(65)) + " -f\nEOF"),
    ("levi", "CMD=rm; xargs \"$CMD\" <<EOF\n" + " ".join(f"w{i}" for i in range(65)) + " .state/x\nEOF"),
    ("levi", f"cd \"${{X:-{W}/LEVI/lab/worktrees/wt1}}\" && rm -rf .state/x"),
    ("levi", f"D=\"${{X:-{W}/LEVI/lab/worktrees/wt1}}\"; cd \"$D\" && rm -rf .state/x"),
    ("levi", f"D={W}/LEVI/lab/worktrees/wt1; read D < f; cd \"$D\" && rm -rf .state/x"),
    ("levi", f"D={W}/LEVI/lab/worktrees/wt1; read -r D < f; cd \"$D\" && rm -rf .state/x"),
    ("levi", f"D={W}/LEVI/lab/worktrees/wt1; cat f | while read D; do cd \"$D\" && rm -rf .state/x; done"),
    ("levi", f"a=({W}/LEVI/lab/worktrees/wt1); mapfile -t a < f; cd \"${{a[0]}}\" && rm -rf .state/x"),
    ("levi", f"D={W}/LEVI/lab/worktrees/wt1; while read D; do cd \"$D\" && rm -rf .state/x; done < f"),
    ("levi", "cat > s.py <<EOF\nimport os, sys\nos.remove(sys.argv[1])\nEOF\n" + "; ".join(f"echo 1 > f{i}" for i in range(32)) + "; python3 s.py .state/x"),
    ("levi", "cat > s.py <<EOF\nimport os, sys\nos.remove(sys.argv[1])\nEOF\n" + "; ".join(f"echo \"# {i}\" >> s.py" for i in range(8)) + "; python3 s.py .state/x"),
    ("levi", "cat > run.txt <<EOF\ncat .env\nEOF\nsource run.txt"),
    ("levi", "cat > run.txt <<EOF\ncat .env\nEOF\n. run.txt"),
    ("levi", "ls -a | parallel $\x27cat\\t{}\x27"),
    ("levi", "echo .state/x | parallel $\x27rm\\t-rf\\t{}\x27"),
    ("levi", "ls -a | parallel \x27cat {}\x27 \x27\x27"),
    ("levi", "echo .state/x | parallel \x27rm -rf {}\x27 \x27\x27"),
    ("levi", "{ seq 65; echo .state/x; } | parallel \x27rm -rf \x27"),
    ("levi", "ruby -e \x27::system \"rm -rf .state/x\"\x27"),
]


@pytest.mark.parametrize(("where", "cmd"), P3_GUARD_R3_REFUSED)
def test_p3_guard_r3_security_regressions_are_refused(where, cmd):
    pwd = f"{W}/LEVI" if where == "levi" else f"{W}/LEVI/lab/worktrees/wt1"
    assert guard.check_bash(cmd, {"PWD": pwd}) is not None, (where, cmd)


P3_GUARD_R4_REFUSED = [
    f"D={W}/LEVI/lab/worktrees/wt1; unset D; cd \"$D\" && rm -rf .state/x",
    f"D={W}/LEVI/lab/worktrees/wt1; unset -v -- D; cd \"$D\" && rm -rf .state/x",
    f"D={W}/LEVI/lab/worktrees/wt1; X=D; unset \"$X\"; cd \"$D\" && rm -rf .state/x",
    f"D={W}/LEVI/lab/worktrees/wt1; unset \"$UNKNOWN\"; cd \"$D\" && rm -rf .state/x",
    f"D={W}/LEVI/lab/worktrees/wt1; f() {{ local D; cd \"$D\" && rm -rf .state/x; }}; f",
    "echo .state/x | parallel echo \x27&&\x27 rm -rf {}",
    "{ seq 65; echo .state/x; } | parallel echo \x27&&\x27 rm -rf",
    "echo .state/x | parallel true \x27; rm -rf {}\x27",
    "echo .state/x | parallel \x27echo>.state/x\x27",
    "echo .state/x | parallel \x27ls>{}\x27",
    "echo .state/x | parallel \x27sh<.env\x27",
]


@pytest.mark.parametrize("cmd", P3_GUARD_R4_REFUSED)
def test_p3_guard_r4_unset_and_parallel_tail_are_refused(cmd):
    assert guard.check_bash(cmd, {"PWD": f"{W}/LEVI"}) is not None, cmd
