#!/usr/bin/env python3
"""PreToolUse guard for coding agents in this repository (standard library only).

Claude Code runs it before every tool call (``.claude/settings.json``); it reads the hook JSON on stdin and exits 2 with
the reason on stderr to refuse, 0 to allow. Each refusal names the rule it replaces, so the prose can go:

* robot-ports  - no connection to the real-robot / policy-server / learner ports (no authentication, they move the arm)
* kill-f       - no ``pkill -f`` / ``pgrep -f`` / ``killall`` (they match the caller and other people's processes)
* dev-server   - no ``next dev`` / ``bun dev`` / watchers (the shared account's inotify budget)
* bun-only     - no npm / yarn / pnpm
* push         - ``git push`` only through ``lab/levi-hub/deploy_push.sh``; never ``--force``; no ``git config`` writes
* secrets      - no ``.env`` file and no ``~/.codex/auth.json`` / credential files
* blind        - frozen and held-out gold sets (R11); a gold annotator sets ``LEVI_BLIND_ACCESS=1`` in its own session
* others       - nothing in another person's folder beside the workspace, ``/root`` or another home
* read-only    - no write into source data, the product ``LEVI/.state`` or user-level agent config

It is a tripwire for honest mistakes, not a sandbox: a determined command can evade a pattern. Tests:
``tests/test_agent_guard.py`` (``python3 scripts/agent_guard.py --selftest`` prints the decision for one command).
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROBOT_PORTS = (5000, 5001, 5100, 7470, 8000, 8010)


def _workspace() -> Path:
    """The maintainer workspace: the parent of the ``LEVI`` checkout this script belongs to (worktrees included);
    ``LEVI_AGENT_WORKSPACE`` overrides it."""
    if os.environ.get("LEVI_AGENT_WORKSPACE"):
        return Path(os.environ["LEVI_AGENT_WORKSPACE"])
    here = Path(__file__).resolve().parent.parent
    for p in (here, *here.parents):
        if p.name == "LEVI":
            return p.parent
    return here.parent


WORKSPACE = _workspace()
HOME = Path(os.path.expanduser("~"))
OWN_MEMORY = HOME / ".claude" / "projects" / str(WORKSPACE).replace("/", "-") / "memory"
_W, _WP, _H = re.escape(str(WORKSPACE)), re.escape(str(WORKSPACE.parent)), re.escape(str(HOME))
_USER = re.escape(HOME.name)

_PORTS = "|".join(str(p) for p in ROBOT_PORTS)
_HOST = r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[?::1\]?|10\.42\.0\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3})"
_CFG_OPTS = (r"(?:\s+(?:--(?:global|local|system|worktree|show-origin|show-scope|bool|int|path|type[= ]\S+|file[= ]\S+)"
             r"|-f\s+\S+))*")
RULES_BASH: list[tuple[str, re.Pattern[str], str]] = [
    ("robot-ports", re.compile(rf"{_HOST}['\"]?\s*[:,]\s*['\"]?(?:{_PORTS})\b"),
     ("real-robot / policy-server / learner port (5000 5001 5100 7470 8000 8010): never connect unless the user "
      "asked for that robot action in this session")),
    ("robot-ports", re.compile(rf"(?:--port[= ]|\bport\s*=\s*|-p\s+)(?:{_PORTS})\b|\b(?:nc|ncat|telnet|websocat)\b[^|;&]*\b(?:{_PORTS})\b"),
     "real-robot / policy-server / learner port (5000 5001 5100 7470 8000 8010)"),
    ("kill-f", re.compile(r"\b(?:pkill|pgrep)\b[^|;&]*\s-[a-zA-Z]*f|\bkillall\b"),
     ("pkill -f / pgrep -f / killall match the caller and other people's processes: take the PID from `ss -ltnp` "
      "and stop only your own process")),
    ("dev-server", re.compile(r"\bnext\s+dev\b|\bbun\s+(?:run\s+)?dev\b|--watch\b"),
     "no dev servers or watchers on the shared host (inotify budget); build and serve through the product restart"),
    ("bun-only", re.compile(r"(?:^|[;&|(\s])(?:npm|yarn|pnpm|npx)\s"),
     "this repository uses bun only (LEVI/.runtime/bun-linux-x64/bun)"),
    ("push", re.compile(r"\bgit\b(?:\s+-C\s+\S+)?(?:\s+-c\s+\S+)*\s+push\b"),
     "push LEVI only through lab/levi-hub/deploy_push.sh (R19); other repositories are pushed by the user"),
    # Only writes: reading the identity (`git config user.name`, `--get-regexp`, `--list`) is how an agent finds out
    # it cannot commit, and refusing it stopped five of eighteen ablation runs (2026-12-11).
    ("push", re.compile(
        r"\bgit\b(?:\s+-C\s+\S+)?(?:\s+-c\s+\S+)*\s+config\b(?:"
        rf"{_CFG_OPTS}\s+(?:set|unset|edit|rename-section|remove-section)\b"
        r"|[^|;&\n]*\s(?:--unset(?:-all)?|--add|--replace-all|--edit|-e|--rename-section|--remove-section)\b"
        rf"|{_CFG_OPTS}\s+[A-Za-z][\w-]*(?:\.[\w.-]+)+\s+(?![|;&)>]|2>)[^\s|;&)])"),
     "do not change git config or the author identity (reading it is fine)"),
]
DEPLOY_PUSH = re.compile(r"(?:^|[\s/])deploy_push\.sh\b")
FORCE = re.compile(r"(?:\bpush\b|deploy_push\.sh)[^|;&]*(?:\s--force\b|\s-f\b|\s--force-with-lease\b|\s\+\S)")

BLIND = re.compile(
    r"(?:^|/)gold/work/(?:screws-frozen|generic-frozen|generic-heldout|confirm3a-frozen)(?:/|$)"
    r"|(?:^|/)gold/confirm3a-frozen(?:/|$)|(?:^|/)gold/frozen/confirm3a-v1\.json\b"
)
SECRET = re.compile(r"(?:^|[/\s'\"=])\.env(?:$|[\s'\"/;|&)])|\.codex/auth\.json|\.credentials\.json|/\.netrc\b")
OTHERS = re.compile(
    rf"{_WP}/(?!{re.escape(WORKSPACE.name)}(?:/|\b))[A-Za-z0-9._-]+|(?:^|[\s'\"=:])/root(?:/|\b)"
    rf"|/home/(?!{_USER}(?:/|\b))[a-z_][a-z0-9_-]*"
)
READ_ONLY_WRITE = re.compile(
    rf"^{_W}/(?:data_robot|online_rollout_data[^/]*)/|^{_W}/LEVI/\.state/|^{_H}/\.codex/"
    rf"|^{_H}/\.claude/(?!projects/{re.escape(OWN_MEMORY.parent.name)}/memory/)"
)
WRITE_BASH = re.compile(
    r"(?:\brm\b|\bmv\b|\bcp\b|\btee\b|\btruncate\b|\bchmod\b|\bsed\s+-i|>{1,2})\s*[^|;&]*?"
    rf"({_W}/(?:data_robot|online_rollout_data[^/\s]*)/\S*|{_W}/LEVI/\.state/\S*|{_H}/\.codex/\S*|~/\.codex/\S*)"
)


def _refuse(rule: str, why: str) -> tuple[str, str]:
    return rule, f"agent_guard [{rule}]: {why}"


def check_bash(cmd: str, env: dict[str, str]) -> tuple[str, str] | None:
    for rule, rx, why in RULES_BASH:
        if rule == "push" and "push" in rx.pattern and DEPLOY_PUSH.search(cmd) and not FORCE.search(cmd):
            continue
        if rx.search(cmd):
            return _refuse(rule, why)
    if FORCE.search(cmd) and (re.search(r"\bgit\b", cmd) or DEPLOY_PUSH.search(cmd)):
        return _refuse("push", "never force-push")
    hit = _check_text(cmd, env)
    if hit:
        return hit
    m = WRITE_BASH.search(cmd)
    if m:
        return _refuse("read-only", f"{m.group(1)} is read-only (source data, the product .state, user-level config)")
    return None


def _check_text(text: str, env: dict[str, str]) -> tuple[str, str] | None:
    if SECRET.search(text):
        return _refuse("secrets", "never read, print, copy or commit .env values or credential files")
    if BLIND.search(text) and env.get("LEVI_BLIND_ACCESS") != "1":
        return _refuse("blind", "frozen/held-out gold sets are blind to the coordinator (R11); use the gold tools' "
                       "`next` and counts")
    if OTHERS.search(text):
        return _refuse("others", "other people's folders and homes are off limits")
    return None


def check_path(path: str, writing: bool, env: dict[str, str]) -> tuple[str, str] | None:
    if not path:
        return None
    absolute = os.path.normpath(os.path.join(env.get("PWD", os.getcwd()), os.path.expanduser(path)))
    hit = _check_text(absolute, env) or _check_text(path, env)
    if hit:
        return hit
    if writing and READ_ONLY_WRITE.search(absolute):
        return _refuse("read-only", f"{absolute} is read-only (source data, the product .state, user-level config)")
    return None


def decide(event: dict, env: dict[str, str] | None = None) -> tuple[str, str] | None:
    env = dict(os.environ if env is None else env)
    if event.get("cwd"):
        env["PWD"] = event["cwd"]
    tool = event.get("tool_name", "")
    data = event.get("tool_input") or {}
    if tool == "Bash":
        return check_bash(str(data.get("command", "")), env)
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return check_path(str(data.get("file_path") or data.get("notebook_path") or ""), True, env)
    if tool in ("Read", "Grep", "Glob"):
        return check_path(str(data.get("file_path") or data.get("path") or ""), False, env) or (
            _check_text(str(data.get("pattern", "")), env) if tool == "Glob" else None
        )
    return None


def main(argv: list[str]) -> int:
    if argv[1:2] == ["--selftest"]:
        hit = check_bash(" ".join(argv[2:]), dict(os.environ))
        print(hit[1] if hit else "allow")
        return 2 if hit else 0
    try:
        event = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0  # not a hook payload: never block on our own parse error
    hit = decide(event)
    if hit:
        print(hit[1], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
