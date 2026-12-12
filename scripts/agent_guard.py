#!/usr/bin/env python3
"""PreToolUse guard for coding agents in this repository (standard library only).

Claude Code runs it before every tool call (``.claude/settings.json``); it reads the hook JSON on stdin and exits 2 with
the reason on stderr to refuse, 0 to allow. Each refusal names the rule it replaces, so the prose can go:

* robot-ports  - no connection to the real-robot / policy-server / learner ports (no authentication, they move the arm)
* kill-f       - no ``pkill`` / ``killall`` / ``pgrep -f`` / ``kill`` of a process group or of ``-1`` (the OS account is
                 shared: they reach other people's and the robot's processes)
* dev-server   - no ``next dev`` / ``bun dev`` / watchers (the shared account's inotify budget)
* bun-only     - no npm / yarn / pnpm
* push         - ``git push`` only through ``lab/levi-hub/deploy_push.sh``; never ``--force``; no ``git config`` writes
* secrets      - no ``.env*`` file, LEVI's ``human.key`` or agent ``credential``, token, SSH key or other credential file
* blind        - frozen and held-out gold sets (R11); a gold annotator sets ``LEVI_BLIND_ACCESS=1`` in its own session
* others       - nothing in another person's folder beside the workspace, ``/root`` or another home
* read-only    - no write into source data, the product ``LEVI/.state`` or user-level agent config

Commands are split into segments at ``;`` ``&&`` ``||`` ``|`` ``&`` and read word by word (``shlex``), so a quoted
message that mentions ``git push`` is not a push, and one allowed segment does not excuse the next. It is a tripwire for
honest mistakes, not a sandbox: a determined command can evade it. An error inside the guard refuses (fail closed).
Tests: ``tests/test_agent_guard.py``; ``python3 scripts/agent_guard.py --selftest <command>`` prints one decision.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

ROBOT_PORTS = (5000, 5001, 5100, 7470, 8000, 8010)
SHARED = ("franka_control",)  # shared infrastructure beside the workspace that may be read (workspace AGENTS.md)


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
PRODUCT = WORKSPACE / "LEVI"
_W, _WP, _H = re.escape(str(WORKSPACE)), re.escape(str(WORKSPACE.parent)), re.escape(str(HOME))
_USER = re.escape(HOME.name)
_END = r"(?=/|$|[\s'\"`;|&)])"

_PORTS = "|".join(str(p) for p in ROBOT_PORTS)
# any host spelling followed by :port (localhost, 0, 127.1, an IPv4 address, a host name, [::1]); `5000:5010p` (sed) is no host
PORT_RX = re.compile(
    rf"(?:\[[0-9a-fA-F:.]*\]|\b[A-Za-z0-9][A-Za-z0-9.-]*)['\"]?\s*:\s*(?:{_PORTS})(?![\d.])"
    rf"|['\"]\s*,\s*(?:{_PORTS})\b"
    rf"|(?:--(?:[\w-]*-)?port[= ]|\bport\s*=\s*)['\"]?(?:{_PORTS})\b"
    rf"|\b(?:nc|ncat|netcat|telnet|websocat|socat)\b[^|;&]*\b(?:{_PORTS})\b|\bssh\b[^|;&]*-p\s*(?:{_PORTS})\b"
)
PORT_WHY = ("real-robot / policy-server / learner port (5000 5001 5100 7470 8000 8010): never connect unless the user "
            "asked for that robot action in this session")
DEV_RX = re.compile(r"\bnext\s+dev\b|\bbun\s+(?:run\s+)?dev\b|--watch\b")
SECRET = re.compile(
    r"(?:^|[/\s'\"=`])\.env(?!\.(?:example|sample|template)\b)(?:\.[\w-]+)?(?=$|[\s'\"/;|&)`])"
    r"|\.codex/auth\.json|\.credentials\.json|/\.netrc\b|\.git-credentials\b|/\.ssh/|gh/hosts\.yml\b"
    r"|huggingface/(?:stored_)?tokens?\b|(?:^|/)human\.key\b|/agent-connections?/\S*credential\b|(?:^|/)credential(?=$|[\s'\"])"
)
BLIND = re.compile(
    r"(?:^|/)gold/work/(?:screws-frozen|generic-frozen|generic-heldout|confirm3a-frozen)(?:/|$)"
    r"|(?:^|/)gold/confirm3a-frozen(?:/|$)|(?:^|/)gold/frozen/confirm3a-v1\.json\b"
    r"|(?:^|/)gold/work/\*|(?:^|/)gold/(?:work/)?\*.*(?:frozen|heldout)"
)
BLIND_PARENT = re.compile(r"(?:^|/)gold(?:/work)?/?$")  # walking these reaches the blind sets
PATHLIKE = re.compile(r"[\w.~*-]*/[\w./~*-]*|[\w.*-]+")  # path-like tokens inside a word (a python -c body, say)
OTHERS = re.compile(
    rf"{_WP}/(?!(?:{re.escape(WORKSPACE.name)}|{'|'.join(map(re.escape, SHARED))}){_END})[A-Za-z0-9._-]+"
    rf"|(?:^|[\s'\"=:])/root(?:/|\b)|/home/(?!{_USER}(?:/|\b))[a-z_][a-z0-9_-]*"
)
READ_ONLY = re.compile(
    rf"^{_W}/(?:data_robot|online_rollout_data[^/]*)(?:/|$)|^{_W}/LEVI/\.state(?:/|$)|^{_H}/\.codex(?:/|$)"
    rf"|^{_H}/\.claude(?:/|$)(?!projects/{re.escape(OWN_MEMORY.parent.name)}/memory(?:/|$))"
)
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix",
                     "--config-env"}
WRAPPERS = {"env", "command", "builtin", "exec", "nohup", "time", "nice", "ionice", "taskset", "timeout", "stdbuf",
            "sudo", "doas", "xargs", "uv", "run"}
WRITE_VERBS = {"rm", "rmdir", "mv", "tee", "truncate", "chmod", "chown", "chgrp", "unlink", "ln", "touch", "mkdir",
               "shred", "dd", "install"}
WALKERS = {"find", "grep", "rg", "du", "tree", "tar", "cp", "rsync", "fd", "zip"}  # plus `ls -R`


def _refuse(rule: str, why: str) -> tuple[str, str]:
    return rule, f"agent_guard [{rule}]: {why}"


def _segments(cmd: str) -> list[list[str]]:
    """Words of each simple command. ``bash -c "..."``, ``$(...)``, backtick, ``<(...)`` and ``>(...)`` bodies
    become segments of their own, and in the outer command each stands for the paths it names, so `rm -rf
    $(find LEVI/.state ...)` and `tee >(cat) LEVI/.state/x` read as the writes they are (rereview m3)."""
    out: list[list[str]] = []
    bodies: list[str] = []

    def stand_in(m: re.Match) -> str:
        body = next(g for g in m.groups() if g is not None)
        bodies.append(body)
        return " ".join(shlex.quote(w) for w in PATHLIKE.findall(body) if "/" in w) or "__subst__"

    for _ in range(4):  # innermost first: `$(cat $(ls x))`
        cmd, n = re.subn(r"\$\(([^()]*)\)|`([^`]*)`|[<>]\(([^()]*)\)", stand_in, cmd)
        if not n:
            break
    for body in bodies:
        out += _segments(body)
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    lex.commenters = ""
    cur: list[str] = []
    skip = False
    for tok in lex:
        if skip:  # the target of a redirection is not an argument
            skip = False
            continue
        if tok == "<<<":  # a here-string's operand is text the command reads: kept as a word (rereview m3)
            continue
        if tok and set(tok) <= set("<>&") and ("<" in tok or ">" in tok):
            if cur and cur[-1].isdigit():
                cur.pop()  # the 2 of 2>/dev/null
            skip = not tok.endswith("&")
            continue
        if tok and set(tok) <= set(";&|()") or tok == "\n":
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        out.append(cur)
    more = []
    for seg in out:
        for i, w in enumerate(seg[:-1]):
            if Path(w).name in ("sh", "bash", "zsh", "dash") and seg[i + 1] in ("-c", "-lc", "-ec"):
                more += _segments(" ".join(seg[i + 2:i + 3]))
    return out + more


def _strip_wrappers(seg: list[str]) -> list[str]:
    i = 0
    while i < len(seg):
        w = seg[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            i += 1
        elif Path(w).name in WRAPPERS:
            i += 1
            while i < len(seg) and (seg[i].startswith("-") or re.fullmatch(r"[\d.]+[smhd]?|[\d,-]+", seg[i])):
                i += 2 if seg[i] in ("-n", "-c", "-s", "-k", "-u", "-p", "-C", "--chdir") else 1
        else:
            break
    return seg[i:]


def _git_sub(seg: list[str]) -> tuple[str, list[str]] | None:
    if not seg or Path(seg[0]).name != "git":
        return None
    i = 1
    while i < len(seg) and seg[i].startswith("-"):
        i += 2 if seg[i] in GIT_OPTS_WITH_ARG else 1
    return (seg[i], seg[i + 1:]) if i < len(seg) else None


def _config_write(args: list[str]) -> bool:
    """`git config` changes something: a write option, a write subcommand, or a key with a value."""
    if args and args[0] in ("set", "unset", "edit", "rename-section", "remove-section"):
        return True
    writes = {"--unset", "--unset-all", "--add", "--replace-all", "--edit", "-e", "--rename-section",
              "--remove-section"}
    if any(a in writes for a in args):
        return not any(a.startswith("--get") for a in args)
    if any(a.startswith("--get") or a in ("-l", "--list") for a in args):
        return False
    pos, i = [], 0
    while i < len(args):
        a = args[i]
        if a in ("-f", "--file", "--blob", "--type", "--default"):
            i += 2
            continue
        if not a.startswith("-"):
            pos.append(a)
        i += 1
    return len(pos) >= 2


def _abs(word: str, env: dict[str, str]) -> str:
    return os.path.normpath(os.path.join(env.get("PWD", os.getcwd()), os.path.expanduser(word)))


def _protected(word: str, env: dict[str, str]) -> bool:
    return bool(word) and not word.startswith("-") and bool(READ_ONLY.search(_abs(word, env)))


def _check_segment(seg: list[str], raw: str, env: dict[str, str]) -> tuple[str, str] | None:
    seg = _strip_wrappers(seg)
    if not seg:
        return None
    verb = Path(seg[0]).name
    args = seg[1:]
    if verb in ("npm", "yarn", "pnpm", "npx"):
        return _refuse("bun-only", "this repository uses bun only (LEVI/.runtime/bun-linux-x64/bun)")
    if verb in ("pkill", "killall") or (verb == "pgrep" and any(a in ("-f", "--full") or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a) for a in args)):
        return _refuse("kill-f", "pkill / killall / pgrep -f match other people's and the robot's processes on this "
                       "shared account: take the PID from `ss -ltnp` and stop only your own process")
    if verb == "kill":
        rest, opts_done = args, False
        if rest and re.fullmatch(r"-(?:\d+|[A-Z]+[A-Z0-9+-]*|s|n)", rest[0]):
            rest = rest[2:] if rest[0] in ("-s", "-n") else rest[1:]
        for a in rest:
            if a == "--":
                opts_done = True
                continue
            if re.fullmatch(r"-\d+", a) or (opts_done and a.startswith("-")):
                return _refuse("kill-f", "kill of a process group or of -1 reaches every process of the shared "
                               "account: stop only your own PID")
    if verb == "deploy_push.sh" or seg[0].endswith("/deploy_push.sh") or (
            verb in ("bash", "sh") and args and args[0].endswith("deploy_push.sh")):
        if any(a in ("--force", "-f", "--force-with-lease") or a.startswith("+") for a in args):
            return _refuse("push", "never force-push")
        return None
    g = _git_sub(seg)
    if g:
        sub, gargs = g
        if sub == "push":
            if any(a == "-f" or a.startswith(("--force", "+"))
                   for a in gargs):
                return _refuse("push", "never force-push")
            return _refuse("push", "push LEVI only through lab/levi-hub/deploy_push.sh (R19); other repositories "
                           "are pushed by the user")
        if sub == "config" and _config_write(gargs):
            return _refuse("push", "do not change git config or the author identity (reading it is fine)")
    # writes into read-only places
    words = [w for w in args if not w.startswith("-")]
    if verb in WRITE_VERBS and any(_protected(w, env) for w in words):
        return _refuse("read-only", "source data, the product .state and user-level agent config are read-only")
    if verb in ("cp", "rsync") and words and (_protected(words[-1], env) or (
            verb == "rsync" and "--remove-source-files" in args and any(_protected(w, env) for w in words))):
        return _refuse("read-only", "source data, the product .state and user-level agent config are read-only")
    if verb == "sed" and any(a.startswith("-i") or a == "--in-place" for a in args) and any(_protected(w, env) for w in words):
        return _refuse("read-only", "source data, the product .state and user-level agent config are read-only")
    if verb == "find" and any(a in ("-delete", "-exec", "-execdir") for a in args) and any(_protected(w, env) for w in words):
        return _refuse("read-only", "source data, the product .state and user-level agent config are read-only")
    if verb.startswith("python") and re.search(r"rmtree|unlink|os\.remove|write_text|write_bytes|open\([^)]*['\"][wa]",
                                                raw):
        for p in re.findall(r"[\w.~-]*/[\w./~-]+", raw):  # every path-like token, whatever quotes it
            if _protected(p, env):
                return _refuse("read-only", "source data, the product .state and user-level agent config are read-only")
    walks = verb in WALKERS or (verb == "ls" and any(re.fullmatch(r"-[a-zA-Z]*R[a-zA-Z]*", a) for a in args))
    if walks and env.get("LEVI_BLIND_ACCESS") != "1" and any(
            BLIND_PARENT.search(_abs(w, env)) for w in words):
        return _refuse("blind", "walking gold/ or gold/work reaches the blind sets (R11); name a non-blind subfolder")
    return None


def check_bash(cmd: str, env: dict[str, str]) -> tuple[str, str] | None:
    if PORT_RX.search(cmd):
        return _refuse("robot-ports", PORT_WHY)
    if DEV_RX.search(cmd):
        return _refuse("dev-server", "no dev servers or watchers on the shared host (inotify budget); build and "
                       "serve through the product restart")
    text = re.sub(r"(?:^|(?<=[\s'\"=:(]))~(?=/)", str(HOME), cmd)
    hit = _check_text(text, env)
    if hit:
        return hit
    segs: list[list[str]] = []
    for line in re.split(r"(?<!\\)\n", text):  # shlex reads a newline as a space: one line at a time
        try:
            segs += _segments(line)
        except ValueError:  # unbalanced quotes (a heredoc body, say): read the raw words instead
            segs += [s.split() for s in re.split(r"&&|\|\||[;&|]", line)]
    for seg in segs:  # where the command starts first: push, kill-f, bun-only answer at once (rereview M1)
        hit = _check_segment(seg, text, env) or _check_blind_words(seg, env)
        if hit:
            return hit
    places = _places(segs, env)
    for m in re.finditer(r"(<|>&|>{1,2}\|?)\s*([^\s;&|()<>]+)", text):  # redirection targets are paths (M1)
        for d in places[-1] if places else [env.get("PWD", os.getcwd())]:
            here = {**env, "PWD": d}
            if m.group(1) != "<" and _protected(m.group(2), here):
                return _refuse("read-only", "source data, the product .state and user-level agent config are read-only")
            hit = _check_blind_words([m.group(2)], here)
            if hit:
                return hit
    seen = set()  # a long script repeats its lines: each (segment, directory) once
    for seg, where in zip(segs, places, strict=True):
        for d in where[1:]:  # where[0] is the start, checked above
            if (key := (tuple(seg), d)) in seen:
                continue
            seen.add(key)
            here = {**env, "PWD": d}
            hit = _check_segment(seg, text, here) or _check_blind_words(seg, here)
            if hit:
                return hit[0], (f"{hit[1]} (read from {d}, where a cd in this command may leave it; after a "
                                "subshell or `cd -`, write the absolute path)")
    return None


PLACES_CAP = 64  # directories beyond the straight cd chain


def _env_dir(seg: list[str]) -> str | None:
    """The DIR of `env -C DIR` / `env --chdir=DIR` at the head of a segment."""
    if not seg or Path(seg[0]).name != "env":
        return None
    for i, w in enumerate(seg[1:], 1):
        if w in ("-C", "--chdir"):
            return seg[i + 1] if i + 1 < len(seg) else None
        if w.startswith("--chdir="):
            return w.split("=", 1)[1]
        if w.startswith("-C") and len(w) > 2:
            return w[2:]
        if not w.startswith("-") and "=" not in w:
            return None
    return None


def _places(segs: list[list[str]], env: dict[str, str]) -> list[list[str]]:
    """For each segment, every directory it may run in (the start first): the start; where the straight
    chain of every earlier `cd`/`pushd` leads (5b361b21's one place, always kept); and each earlier target
    read from every directory found before it. A `cd` the shell does not keep (a subshell, `$(...)`, a
    pipe, a failed `cd` before `;`, `popd`, `cd -`) leaves the command where it was, so a `cd` only adds
    places (review 2026-12-12, B1). One pass in order, the union capped at PLACES_CAP while it grows
    (rereview M1: rounds of every target from every place grew to thousands and took 11-16 s); a loop gets
    a second pass, its later `cd` running before earlier words. Past the cap a place is missed only when
    neither the start nor the straight chain leads there."""
    start = env.get("PWD", os.getcwd())
    found, chain = {start: None}, start
    loops = any(seg and seg[0] in ("for", "while", "until", "select") for seg in segs)
    out: list[list[str]] = []
    for last in ([False, True] if loops else [True]):
        for seg in segs:
            chdir = _env_dir(seg)  # `env -C DIR cmd` runs cmd in DIR (rereview m3)
            for d in [_abs(chdir, {**env, "PWD": f}) for f in found] if chdir else []:
                if len(found) >= PLACES_CAP:
                    break
                found.setdefault(d, None)
            if last:
                out.append(list(found) + ([chain] if chain not in found else []))
            words = _strip_wrappers(seg)
            if not words or words[0] not in ("cd", "pushd"):
                continue
            named = [w for w in words[1:] if not w.startswith("-")]
            target = named[0] if named else str(HOME)
            chain = _abs(target, {**env, "PWD": chain})
            for d in [chain, *(_abs(target, {**env, "PWD": f}) for f in found)]:
                if len(found) >= PLACES_CAP:
                    break
                found.setdefault(d, None)
    return out


def _check_blind_words(seg: list[str], env: dict[str, str]) -> tuple[str, str] | None:
    """Every word, and every path-like token inside a word, read as a path from the current directory:
    `cat gold/work/screws-frozen/x` run in the hub and `cd gold/work && cat screws-frozen/x` name a blind
    set as surely as its absolute path does (INV-09; the text rule above needs a `/` before `gold/`)."""
    if env.get("LEVI_BLIND_ACCESS") == "1":
        return None
    for word in seg:
        for token in {word, *PATHLIKE.findall(word)}:
            if token and not token.startswith("-") and BLIND.search(_abs(token, env)):
                return _refuse("blind", "frozen/held-out gold sets are blind to the coordinator (R11); use the gold "
                               "tools' `next` and counts")
    return None


def _check_text(text: str, env: dict[str, str]) -> tuple[str, str] | None:
    if SECRET.search(text):
        return _refuse("secrets", "never read, print, copy or commit .env values, LEVI's human key or agent "
                       "credentials, tokens or credential files")
    if env.get("LEVI_BLIND_ACCESS") != "1":
        norm = re.sub(r"/\./", "/", re.sub(r"/{2,}", "/", text))
        if BLIND.search(norm):
            return _refuse("blind", "frozen/held-out gold sets are blind to the coordinator (R11); use the gold "
                           "tools' `next` and counts")
    if OTHERS.search(text):
        return _refuse("others", "other people's folders and homes are off limits")
    return None


def check_path(path: str, writing: bool, env: dict[str, str]) -> tuple[str, str] | None:
    if not path:
        return None
    absolute = _abs(path, env)
    hit = _check_text(absolute, env) or _check_text(path, env)
    if hit:
        return hit
    if writing and READ_ONLY.search(absolute):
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
    if tool == "WebFetch":
        return _refuse("robot-ports", PORT_WHY) if PORT_RX.search(str(data.get("url", ""))) else None
    if tool in ("Read", "Grep", "Glob"):
        path = str(data.get("file_path") or data.get("path") or "")
        hit = check_path(path, False, env) or _check_text(str(data.get("pattern", "")) if tool == "Glob" else "", env)
        if hit:
            return hit
        if tool in ("Grep", "Glob") and env.get("LEVI_BLIND_ACCESS") != "1" and path and BLIND_PARENT.search(
                _abs(path, env)):
            return _refuse("blind", "searching gold/ or gold/work reaches the blind sets (R11); name a non-blind "
                           "subfolder")
    return None


def main(argv: list[str]) -> int:
    if argv[1:2] == ["--selftest"]:
        hit = check_bash(" ".join(argv[2:]), dict(os.environ))
        print(hit[1] if hit else "allow")
        return 2 if hit else 0
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            raise TypeError("the hook payload is not a JSON object")
        hit = decide(event)
    except Exception as e:  # noqa: BLE001 - fail closed: a guard that crashes must not let the call through
        print(f"agent_guard [error]: refused because the guard could not decide ({type(e).__name__}: {e}); "
              "fix scripts/agent_guard.py or tell the user", file=sys.stderr)
        return 2
    if hit:
        print(hit[1], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
