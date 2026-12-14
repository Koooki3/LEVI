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
* secrets      - no ``.env*`` file, LEVI's ``human.key``, RI's ``ri-operator.key`` or agent ``credential``, token, SSH key or other credential file
* blind        - frozen and held-out gold sets (R11); a gold annotator sets ``LEVI_BLIND_ACCESS=1`` in its own session
* others       - nothing in another person's folder beside the workspace, ``/root`` or another home
* read-only    - no write into source data, the product ``LEVI/.state`` or user-level agent config
* input-limit  - a command or path over the byte limit, or with ``$(`` / backtick / ``<(`` nested over the depth limit
* unparsed-shell - the command has a shell form the parser does not read
* complex      - the per-directory checks of one command pass a fixed work budget

An input longer than ``MAX_INPUT_BYTES`` or nested deeper than ``MAX_NESTING`` is refused at once (rule ``input-limit``):
the hook has a 10 s timeout that lets the call through, and the parsing cost grows faster than the input.

A command is read as shell, not as text: a parser (``_P``) builds a tree of lists, pipelines, subshells, loops,
substitutions, redirections and heredocs, and ``_E`` walks it in order with an abstract working directory (every
directory a ``cd`` may have left the command in; UNKNOWN after a ``cd`` it cannot follow). A word is checked as a path
where it is one; the prose of a heredoc given to ``cat``, an ``echo``, a sed script, a commit message or a free-text
option (``--note``, ``--evidence`` ...) is data and is not scanned, while the text a shell, ``eval`` or an interpreter
gets (``bash -c``, a pipe or heredoc into ``bash``, ``python3 - <<EOF``) is read as the code it is. A form the parser does
not read is refused as ``unparsed-shell`` (fail closed), and so is an error inside the guard. It stops honest mistakes;
a deliberately constructed command can get past it.
Tests: ``tests/test_agent_guard.py``; ``python3 scripts/agent_guard.py --selftest <command>`` prints one decision.
"""

from __future__ import annotations

import fnmatch
import functools
import itertools
import json
import os
import re
import shlex
import sys
from pathlib import Path

ROBOT_PORTS = (5000, 5001, 5100, 7470, 8000, 8010)
# Fixed limits. The hook times out at 10 s and a timeout lets the call through, while the regex scans in
# PORT_RX and the segment checks grow faster than the input (``a.a.a.`` took 12 s at 48 KB; at 8 KB the slowest known
# input takes under 1 s, see WORST_UNDER_THE_LIMIT in the tests). A longer or deeper-nested input is refused at once
# instead; the longest command in tests/test_agent_guard.py is 79 bytes and the deepest nesting in it is 1, so a real
# command stays far below both.
MAX_INPUT_BYTES = 8192
MAX_NESTING = 8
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
# RI's operator key (scripts/ri_levi.py reads it, nobody else); also matched with quotes and backslashes
# removed, which only this name gets: a sed expression like 's/\.env//' must stay allowed
RI_KEY = re.compile(r"(?<![\w.-])ri-operator\.key\b")
SECRET = re.compile(
    r"(?:^|[/\s'\"=`])\.env(?!\.(?:example|sample|template)\b)(?:\.[\w-]+)?(?=$|[\s'\"/;|&)`])"
    r"|\.codex/auth\.json|\.credentials\.json|/\.netrc\b|\.git-credentials\b|/\.ssh/|gh/hosts\.yml\b"
    r"|huggingface/(?:stored_)?tokens?\b|(?:^|/)human\.key\b|/agent-connections?/\S*credential\b|(?:^|/)credential(?=$|[\s'\"])"
    r"|" + RI_KEY.pattern
)
BLIND = re.compile(
    r"(?:^|/)gold/work/(?:screws-frozen|generic-frozen|generic-heldout|confirm3a-frozen)(?:/|$)"
    r"|(?:^|/)gold/confirm3a-frozen(?:/|$)|(?:^|/)gold/frozen/confirm3a-v1\.json\b"
    r"|(?:^|/)gold/work/\*|(?:^|/)gold/(?:work/)?\*.*(?:frozen|heldout)"
)
BLIND_PARENT = re.compile(r"(?:^|/)gold(?:/work)?/?$")  # walking these reaches the blind sets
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
            "sudo", "doas", "xargs", "parallel", "uv", "run"}
WRITE_VERBS = {"rm", "rmdir", "mv", "tee", "truncate", "chmod", "chown", "chgrp", "unlink", "ln", "touch", "mkdir",
               "shred", "dd", "install"}
WALKERS = {"find", "grep", "rg", "du", "tree", "tar", "cp", "rsync", "fd", "zip"}  # plus `ls -R`


def _refuse(rule: str, why: str) -> tuple[str, str]:
    return rule, f"agent_guard [{rule}]: {why}"


def _nesting(text: str) -> int:
    # quotes are ignored, so a quoted `$(` counts too: over-counting only refuses an input that deep
    stack: list[bool] = []  # True for a substitution, False for a plain subshell or group
    subs = bt = esc = deepest = 0  # open substitutions, an open backtick, an open escaped backtick inside it
    for i, ch in enumerate(text):
        if ch == "(":
            stack.append(i > 0 and text[i - 1] in "$<>")
            subs += stack[-1]
        elif ch == ")" and stack:
            subs -= stack.pop()
        elif ch == "`":
            if i > 0 and text[i - 1] == "\\":
                esc = (1 - esc) if bt else 0
            else:
                bt, esc = 1 - bt, 0
        deepest = max(deepest, subs + bt + esc)
    return deepest


def _input_limit(text: str) -> tuple[str, str] | None:
    if len(text.encode("utf-8", "replace")) > MAX_INPUT_BYTES or _nesting(text) > MAX_NESTING:
        return _refuse("input-limit", f"input over {MAX_INPUT_BYTES} bytes or nested over {MAX_NESTING} levels of "
                       "$( ) / backticks / <( ): the guard cannot check it in time. Put the command in a script "
                       "file (Write tool) and run that file")
    return None

# --- the shell parser -------------------------------------------------------------------------------------------
# A POSIX-shell reader (plus the bash/zsh forms an agent writes) that returns a small tree. It decides what a command
# is from its structure, not from its text: a quoted word, a heredoc body or a message is a word or a body, never a
# command. A form it does not read raises _Unparsed, and the command is refused (fail closed).

class _Unparsed(Exception):
    # a shell form the parser does not read: the command is refused
    pass


class _W:
    # One word. ``text`` has quotes removed and expansions kept as written; ``dyn`` says an expansion, brace or tilde
    # form makes its value unknown; ``subs`` are the command lists inside it (``$( )``, backticks, ``<( )``).

    __slots__ = ("dyn", "glob", "last", "proc", "quoted", "stand", "subs", "text")

    def __init__(self) -> None:
        self.text = ""
        self.last = ""  # the last plain character read (for ``x=(``, ``@(`` and ``a=~``)
        self.dyn = self.glob = self.quoted = False
        self.subs: list = []
        self.proc: list = []
        self.stand: list[str] | None = None


class _R:
    # A redirection; a heredoc keeps its ``body`` and whether its delimiter was quoted (``literal``).

    __slots__ = ("body", "literal", "op", "subs", "target")

    def __init__(self, op: str, target: _W) -> None:
        self.op, self.target = op, target
        self.body: str | None = None
        self.literal = False
        self.subs: list = []


_BLANK = " \t"
_STOP = " \t\n;&|()<>'\"\\$`"
_REDIR_OPS = ("<<<", "<<-", "<<", "<&", "<>", "<", ">>", ">&", ">|", ">", "&>>", "&>")
_FDSPEC = re.compile(r"(?:\d+|\{[A-Za-z_]\w*\})(?=[<>])")
_ASSIGN = re.compile(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")
_VAR = re.compile(r"[A-Za-z_]\w*")
_ANSI = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "v": "\v",
         "\\": "\\", "'": "'", '"': '"', "?": "?"}
MAX_LEVEL = 40  # nested compound commands and groups


class _P:
    def __init__(self, text: str, depth: int) -> None:
        self.s, self.n, self.i, self.depth = text, len(text), 0, depth
        self.pending: list[_R] = []  # heredocs whose body starts after the next newline
        self.level = 0

    def peek(self, k: int) -> str:
        j = self.i + k
        return self.s[j] if j < self.n else ""

    def blank(self) -> None:
        # Blanks, line continuations and comments (not newlines).
        s = self.s
        while self.i < self.n:
            c = s[self.i]
            if c in _BLANK:
                self.i += 1
            elif c == "\\" and s.startswith("\n", self.i + 1):
                self.i += 2
            elif c == "#":
                j = s.find("\n", self.i)
                self.i = self.n if j < 0 else j
            else:
                break

    def newlines(self) -> None:
        while True:
            self.blank()
            if self.peek(0) != "\n":
                return
            self.i += 1
            if self.pending:
                self.heredocs()

    def bare(self) -> str:
        # The unquoted run at the cursor, up to a blank or operator: what a reserved word looks like.
        j, s = self.i, self.s
        while j < self.n and s[j] not in _STOP:
            j += 1
        return "" if j < self.n and s[j] in "'\"\\$`" else s[self.i:j]

    def at_stop(self, stop: frozenset | set) -> bool:
        c = self.peek(0)
        if c == ")":
            return ")" in stop
        if c == ";":
            return ";;" in stop and self.s.startswith((";;", ";&"), self.i)
        return bool(stop) and self.bare() in stop

    def keyword(self, word: str) -> None:
        self.newlines()
        if self.bare() != word:
            raise _Unparsed(f"expected `{word}`")
        self.i += len(word)

    def heredocs(self) -> None:
        s = self.s
        for r in self.pending:
            delim, strip, lines = r.target.text, r.op == "<<-", []
            while self.i < self.n:
                j = s.find("\n", self.i)
                line = s[self.i:self.n if j < 0 else j]
                self.i = self.n if j < 0 else j + 1
                if (line.lstrip("\t") if strip else line) == delim:
                    break
                lines.append(line.lstrip("\t") if strip else line)
            r.body = "".join(line + "\n" for line in lines)
            if not r.literal:
                r.subs = _P(r.body, self.depth + 1).expansions()
        self.pending = []

    def expansions(self) -> list:
        # The command lists inside the text of an unquoted heredoc.
        w = _W()
        self.read_dq(w, [], None)
        return w.subs

    def program(self) -> tuple:
        node = self.plist(frozenset())
        if self.i < self.n:
            raise _Unparsed(f"unexpected {self.peek(0)!r}")
        self.heredocs()
        return node

    def plist(self, stop: frozenset | set) -> tuple:
        items = []
        while True:
            self.newlines()
            if self.i >= self.n or self.at_stop(stop):
                break
            node = self.andor()
            self.blank()
            c, bg = self.peek(0), False
            if c == ";" and not self.s.startswith((";;", ";&"), self.i):
                self.i += 1
            elif c == "&":
                bg = True
                self.i += 1
            elif c not in ("", "\n") and not self.at_stop(stop):
                raise _Unparsed(f"unexpected {c!r}")
            items.append((node, bg))
        return ("list", items)

    def andor(self) -> tuple:
        first = self.pipeline()
        rest = []
        while True:
            self.blank()
            if self.s.startswith(("&&", "||"), self.i):
                op = self.s[self.i:self.i + 2]
                self.i += 2
                self.newlines()
                rest.append((op, self.pipeline()))
            else:
                return ("andor", first, rest) if rest else first

    def pipeline(self) -> tuple:
        self.blank()
        neg = False
        while self.bare() == "!" and self.peek(1) in (" ", "\t", "\n"):
            neg = True
            self.i += 1
            self.blank()
        cmds = [self.command()]
        while True:
            self.blank()
            if self.peek(0) == "|" and self.peek(1) != "|":
                self.i += 2 if self.peek(1) == "&" else 1
                self.newlines()
                cmds.append(self.command())
            else:
                return cmds[0] if len(cmds) == 1 and not neg else ("pipe", cmds, neg)

    def command(self) -> tuple:
        self.level += 1
        if self.level > MAX_LEVEL:
            raise _Unparsed("nested too deeply")
        try:
            return self._command()
        finally:
            self.level -= 1

    def redirs(self) -> list:
        out = []
        while True:
            self.blank()
            r = self.redirect()
            if r is None:
                return out
            out.append(r)

    def _command(self) -> tuple:
        self.blank()
        w, c = self.bare(), self.peek(0)
        if w == "!" and self.peek(1) in (" ", "\t", "\n"):
            self.i += 1
            return self._command()
        tm = re.match(r"time(?:[ \t]+-p)?(?=[ \t]*[({])", self.s[self.i:self.i + 16]) if w == "time" else None
        if tm is not None:
            self.i += tm.end()  # the keyword (with optional -p) before a compound command; ``time cmd`` is the wrapper
            return self._command()
        if c == "(":
            return self.paren()
        compound = {"{": self.brace_group, "if": self.if_, "while": self.while_, "until": self.while_,
                    "for": self.for_, "select": self.for_, "case": self.case, "function": self.function}
        return compound[w]() if w in compound else self.simple()

    def brace_group(self) -> tuple:
        self.i += 1
        body = self.plist({"}"})
        self.keyword("}")
        return ("group", body, self.redirs())

    def while_(self) -> tuple:
        self.i += len(self.bare())
        cond = self.plist({"do"})
        self.keyword("do")
        body = self.plist({"done"})
        self.keyword("done")
        return ("loop", cond, body, self.redirs())

    def function(self) -> tuple:
        self.i += 8
        self.blank()
        name = self.word().text
        self.blank()
        if self.peek(0) == "(":
            self.i += 1
            self.blank()
            if self.peek(0) != ")":
                raise _Unparsed("function definition")
            self.i += 1
        self.newlines()
        return ("func", name, self.command())

    def paren(self) -> tuple:
        if self.s.startswith("((", self.i):
            a = self.arith()
            if a is not None:
                return ("simple", [], [a], self.redirs())
        self.i += 1
        body = self.plist({")"})
        if self.peek(0) != ")":
            raise _Unparsed("unterminated (")
        self.i += 1
        return ("sub", body, self.redirs())

    def if_(self) -> tuple:
        self.i += 2
        arms, els = [], None
        cond = self.plist({"then"})
        self.keyword("then")
        arms.append((cond, self.plist({"elif", "else", "fi"})))
        while True:
            self.newlines()
            w = self.bare()
            if w == "elif":
                self.i += 4
                cond = self.plist({"then"})
                self.keyword("then")
                arms.append((cond, self.plist({"elif", "else", "fi"})))
            elif w == "else":
                self.i += 4
                els = self.plist({"fi"})
            elif w == "fi":
                self.i += 2
                return ("if", arms, els, self.redirs())
            else:
                raise _Unparsed("expected `fi`")

    def for_(self) -> tuple:
        self.i += len(self.bare())
        self.blank()
        words: list[_W] = []
        var = ""
        if self.s.startswith("((", self.i):
            a = self.arith()
            if a is None:
                raise _Unparsed("for ((")
            words.append(a)
        else:
            var = self.word().text
            self.newlines()
            if self.bare() == "in":
                self.i += 2
                while True:
                    self.blank()
                    if self.peek(0) in ("", "\n", ";"):
                        break
                    words.append(self.word())
        self.blank()
        if self.peek(0) == ";":
            self.i += 1
        self.keyword("do")
        body = self.plist({"done"})
        self.keyword("done")
        return ("loop", words, body, self.redirs(), var)

    def case(self) -> tuple:
        self.i += 4
        self.blank()
        subject = self.word()
        self.keyword("in")
        arms = []
        while True:
            self.newlines()
            if self.bare() == "esac":
                self.i += 4
                return ("case", subject, arms, self.redirs())
            if self.peek(0) == "(":
                self.i += 1
            pats = []
            while True:
                self.blank()
                pats.append(self.word())
                self.blank()
                if self.peek(0) == "|":
                    self.i += 1
                    continue
                break
            if self.peek(0) != ")":
                raise _Unparsed("case pattern")
            self.i += 1
            arms.append((pats, self.plist({";;", "esac"})))
            if self.s.startswith(";;&", self.i):
                self.i += 3
            elif self.s.startswith((";;", ";&"), self.i):
                self.i += 2

    def simple(self) -> tuple:
        assigns: list[tuple[str, _W]] = []
        words: list[_W] = []
        redirs: list[_R] = []
        while True:
            self.blank()
            c = self.peek(0)
            if c == "" or c in "\n;)|" or (c == "&" and not self.s.startswith("&>", self.i)):
                break
            r = self.redirect()
            if r is not None:
                redirs.append(r)
                continue
            if c == "(":
                if len(words) == 1 and not assigns and not words[0].dyn:  # name() { ...; }
                    self.i += 1
                    self.blank()
                    if self.peek(0) != ")":
                        raise _Unparsed("function definition")
                    self.i += 1
                    self.newlines()
                    return ("func", words[0].text, self.command())
                raise _Unparsed("unexpected (")
            w = self.word()
            if not words and _ASSIGN.match(w.text):
                lhs = w.text.split("=", 1)[0].rstrip("+").split("[", 1)[0]
                assigns.append((lhs, w))
                continue
            words.append(w)
            if not assigns and len(words) == 1 and w.text == "[[":
                self.test_words(words)
        if not (assigns or words or redirs):
            raise _Unparsed(f"no command at {self.peek(0)!r}")
        return ("simple", assigns, words, redirs)

    def test_words(self, words: list[_W]) -> None:
        # ``[[ ... ]]``: ``&& || < > ( )`` are words in it.
        while True:
            self.blank()
            c = self.peek(0)
            if c in ("", "\n"):
                raise _Unparsed("unterminated [[")
            if c in "&|()<>;" and not (c in "<>" and self.peek(1) == "("):
                j = self.i
                while j < self.n and self.s[j] in "&|()<>;":
                    j += 1
                w = _W()
                w.text, self.i = self.s[self.i:j], j
            else:
                w = self.word()
            words.append(w)
            if w.text == "]]":
                return

    def redirect(self) -> _R | None:
        s = self.s
        j = self.i
        m = _FDSPEC.match(s, j)
        if m:
            j = m.end()
        for op in _REDIR_OPS:
            if s.startswith(op, j):
                break
        else:
            return None
        if op[0] == "&" and m:
            return None
        if op in ("<", ">") and not m and s.startswith("(", j + 1):
            return None  # <( ) and >( ): a process substitution, read as a word
        self.i = j + len(op)
        self.blank()
        if self.peek(0) in ("", "\n", ";", "&", "|", ")", "("):
            raise _Unparsed(f"redirection {op} without a target")
        r = _R(op, self.word())
        if op in ("<<", "<<-"):
            r.literal = r.target.quoted
            self.pending.append(r)
        return r

    def word(self) -> _W:
        w, t = _W(), []
        while self.i < self.n and self.piece(w, t):
            pass
        w.text = "".join(t)
        if not (w.text or w.quoted):
            raise _Unparsed(f"empty word at {self.peek(0)!r}")
        if "{" in w.text and "}" in w.text and ("," in w.text or ".." in w.text):
            w.dyn = True  # brace expansion
        return w

    def piece(self, w: _W, t: list) -> bool:
        # One quoted part, expansion or character of a word; False at the end of the word.
        c = self.s[self.i]
        if c in " \t\n;&|)" or (c in "<>" and not self.s.startswith("(", self.i + 1)):
            return False
        if c in "<>":
            self.proc_sub(w, t)
        elif c == "(":
            return self.paren_in_word(w, t)
        elif c == "\\":
            self.escape(w, t)
        elif c == "~" and (not t or (w.last and w.last in "=:" and _ASSIGN.match("".join(t)))):
            self.tilde(w, t)
            w.last = ""
        elif c in "'\"$`":
            self.quoted_part(w, t, c)
        else:
            w.glob = w.glob or c in "*?["
            t.append(c)
            self.i += 1
            w.last = c
        return True

    def proc_sub(self, w: _W, t: list) -> None:
        self.i += 2
        node = self.csub()
        w.subs.append(node)
        w.proc.append(node)
        w.dyn, w.last = True, ""
        t.append("/dev/fd/63")

    def paren_in_word(self, w: _W, t: list) -> bool:
        # ``@(a|b)`` and ``a=(1 2)`` belong to the word; any other ``(`` ends it.
        if (w.last and w.last in "@?*+!") or (w.last == "=" and _ASSIGN.fullmatch("".join(t))):
            t.append(self.group_text(w, "(", ")"))
            w.dyn = w.glob = True
            w.last = ")"
            return True
        return False

    def escape(self, w: _W, t: list) -> None:
        nx = self.s[self.i + 1:self.i + 2]
        if nx == "\n":
            self.i += 2
            return
        self.i += 2 if nx else 1
        t.append(nx or "\\")
        w.quoted, w.last = True, ""

    def quoted_part(self, w: _W, t: list, c: str) -> None:
        if c == "'":
            j = self.s.find("'", self.i + 1)
            if j < 0:
                raise _Unparsed("unterminated '")
            t.append(self.s[self.i + 1:j])
            self.i, w.quoted = j + 1, True
        elif c == '"':
            self.i += 1
            self.read_dq(w, t, '"')
            w.quoted = True
        elif c == "$":
            self.read_dollar(w, t, False)
        else:
            self.read_backtick(w, t, False)
        w.last = ""

    def tilde(self, w: _W, t: list) -> None:
        s, j = self.s, self.i + 1
        while j < self.n and (s[j].isalnum() or s[j] in "_.+-"):
            j += 1
        if j < self.n and s[j] not in "/ \t\n;&|)<>":
            t.append("~")
            self.i += 1
            return
        user = s[self.i:j]
        home = os.path.expanduser(user)
        t.append(home)
        if home == user:
            w.dyn = True  # ~+, ~-, ~1, an unknown user
        self.i = j

    def read_dq(self, w: _W, t: list, term: str | None) -> None:
        # Inside double quotes (or an unquoted heredoc body when ``term`` is None) up to the closing quote.
        s = self.s
        while True:
            if self.i >= self.n:
                if term is None:
                    return
                raise _Unparsed('unterminated "')
            c = s[self.i]
            if c == term:
                self.i += 1
                return
            if c == "\\":
                nx = s[self.i + 1:self.i + 2]
                if nx == "\n":
                    self.i += 2
                elif nx and nx in '$`"\\':
                    t.append(nx)
                    self.i += 2
                else:
                    t.append("\\")
                    self.i += 1
            elif c == "$":
                self.read_dollar(w, t, True)
            elif c == "`":
                self.read_backtick(w, t, True)
            else:
                t.append(c)
                self.i += 1

    def csub(self) -> tuple:
        # The list of a ``$( )`` or ``<( )`` whose opener is already read.
        if self.depth >= MAX_NESTING + 2:
            raise _Unparsed("nested too deeply")
        self.depth += 1
        node = self.plist({")"})
        self.depth -= 1
        if self.peek(0) != ")":
            raise _Unparsed("unterminated $(")
        self.i += 1
        return node

    def arith(self) -> _W | None:
        # ``((...))`` at the cursor as one word; None (cursor unchanged) when it is no arithmetic. Its text is also read
        #         as a list, since ``$((a) && (b))`` is a substitution of two subshells.
        save = self.i
        inner = _W()
        raw = self.group_text(inner, "(", ")")
        if not raw.startswith("((") or not raw.endswith("))"):
            self.i = save
            return None
        w = _W()
        w.text, w.dyn = raw, True
        try:
            w.subs.append(_P(raw[1:-1], self.depth + 1).program())
        except _Unparsed:
            w.subs = inner.subs
        return w

    def group_text(self, w: _W, o: str, c: str) -> str:
        # The raw text from the opener ``o`` at the cursor to its matching ``c``; expansions inside add to ``w``.
        s, depth, t = self.s, 0, []
        while self.i < self.n:
            ch, k = s[self.i], self.i
            if ch == o:
                depth += 1
                self.i += 1
            elif ch == c:
                depth -= 1
                self.i += 1
                if depth == 0:
                    t.append(s[k:self.i])
                    return "".join(t)
            elif ch == "\\":
                self.i += 2
            elif self.skip_part(w, ch):
                pass
            else:
                self.i += 1
            t.append(s[k:self.i])
        raise _Unparsed(f"unterminated {o}")

    def skip_part(self, w: _W, ch: str) -> bool:
        # Past one quoted part or expansion at the cursor (its expansions add to ``w``); False for any other character.
        if ch == "'":
            j = self.s.find("'", self.i + 1)
            if j < 0:
                raise _Unparsed("unterminated '")
            self.i = j + 1
        elif ch == '"':
            self.i += 1
            self.read_dq(w, [], '"')
        elif ch == "$":
            self.read_dollar(w, [], False)
        elif ch == "`":
            self.read_backtick(w, [], False)
        else:
            return False
        return True

    def read_dollar(self, w: _W, t: list, dq: bool) -> None:
        nx = self.s[self.i + 1:self.i + 2]
        if nx == "(":
            self.dollar_paren(w, t)
        elif nx == "{":
            self.i += 1
            raw = "$" + self.group_text(w, "{", "}")
            if raw == "${HOME}":
                raw = str(HOME)
            else:
                w.dyn = True
            t.append(raw)
        elif nx == "'" and not dq:
            self.ansi(t)
            w.quoted = True
        elif nx == '"' and not dq:
            self.i += 2
            self.read_dq(w, t, '"')
            w.quoted = True
        else:
            self.dollar_name(w, t, nx)

    def dollar_paren(self, w: _W, t: list) -> None:
        i = self.i
        if self.s.startswith("((", i + 1):
            self.i = i + 1
            a = self.arith()
            if a is not None:
                w.subs += a.subs
                w.dyn = True
                t.append("$" + a.text)
                return
        self.i = i + 2
        w.subs.append(self.csub())
        w.dyn = True
        t.append(self.s[i:self.i])

    def dollar_name(self, w: _W, t: list, nx: str) -> None:
        i = self.i
        m = _VAR.match(self.s, i + 1)
        if m:
            self.i = m.end()
            if m.group() == "HOME":
                t.append(str(HOME))
            else:
                t.append("$" + m.group())
                w.dyn = True
        elif nx and (nx.isdigit() or nx in "@*#?-$!"):
            self.i = i + 2
            t.append("$" + nx)
            w.dyn = True
        else:
            self.i = i + 1
            t.append("$")

    def ansi(self, t: list) -> None:
        # ``$'...'`` at the cursor (on the ``$``): the string with its escapes decoded.
        s, j, out = self.s, self.i + 2, []
        while j < self.n:
            ch = s[j]
            if ch == "'":
                self.i = j + 1
                t.append("".join(out))
                return
            if ch == "\\" and j + 1 < self.n:
                e = s[j + 1]
                m = None
                if e == "x":
                    m = re.match(r"[0-9a-fA-F]{1,2}", s[j + 2:j + 4])
                    if m:
                        out.append(chr(int(m.group(), 16)))
                        j += 2 + len(m.group())
                        continue
                elif e in "01234567":
                    m = re.match(r"[0-7]{1,3}", s[j + 1:j + 4])
                    out.append(chr(int(m.group(), 8)))
                    j += 1 + len(m.group())
                    continue
                elif e in "uU":
                    m = re.match(rf"[0-9a-fA-F]{{1,{4 if e == 'u' else 8}}}", s[j + 2:j + 10])
                    if m:
                        out.append(chr(int(m.group(), 16)))
                        j += 2 + len(m.group())
                        continue
                out.append(_ANSI.get(e, "\\" + e))
                j += 2
                continue
            out.append(ch)
            j += 1
        raise _Unparsed("unterminated $'")

    def read_backtick(self, w: _W, t: list, dq: bool) -> None:
        s, i = self.s, self.i
        j, buf = i + 1, []
        while True:
            if j >= self.n:
                raise _Unparsed("unterminated `")
            ch = s[j]
            if ch == "`":
                break
            if ch == "\\" and j + 1 < self.n and (s[j + 1] in "`\\$" or (dq and s[j + 1] == '"')):
                buf.append(s[j + 1])
                j += 2
                continue
            buf.append(ch)
            j += 1
        self.i = j + 1
        if self.depth >= MAX_NESTING + 2:
            raise _Unparsed("nested too deeply")
        w.subs.append(_P("".join(buf), self.depth + 1).program())
        w.dyn = True
        t.append(s[i:self.i])


@functools.lru_cache(maxsize=256)
def _parse(text: str) -> tuple:
    return _P(text, 0).program()


_CHILDREN = {
    "list": lambda n: [x for x, _ in n[1]],
    "andor": lambda n: [n[1], *(x for _, x in n[2])],
    "pipe": lambda n: list(n[1]),
    "sub": lambda n: [n[1]],
    "group": lambda n: [n[1]],
    "if": lambda n: [x for c, b in n[1] for x in (c, b)] + ([n[2]] if n[2] else []),
    "loop": lambda n: ([n[1]] if n[1] and n[1][0] == "list" else []) + [n[2]],
    "case": lambda n: [b for _, b in n[2]],
    "func": lambda n: [n[2]],
}


def _children(node: tuple) -> list[tuple]:
    return _CHILDREN[node[0]](node) if node[0] in _CHILDREN else []


def _simples(node: tuple):
    # Every simple command in the tree, then those inside the substitutions of its words and redirections.
    stack = [node]
    while stack:
        n = stack.pop()
        if n[0] == "simple":
            yield n
            for _, v in n[1]:
                stack += v.subs
            for w in n[2]:
                stack += w.subs
            for r in n[3]:
                stack += r.subs + r.target.subs
        else:
            stack += _children(n)

# --- reading the tree ---------------------------------------------------------------------------------------------
# The evaluator walks the tree in order with an abstract working directory (a set of absolute paths) and applies the
# path rules to the words that are paths. Words in data positions (an echo, a heredoc given to cat, a sed script, a
# commit message, a free-text option value) are not scanned; a shell, eval or interpreter given text is.

SECRET_WHY = ("never read, print, copy or commit .env values, LEVI's human key or agent credentials, tokens or "
              "credential files")
BLIND_WHY = "frozen/held-out gold sets are blind to the coordinator (R11); use the gold tools' `next` and counts"
OTHERS_WHY = "other people's folders and homes are off limits"
RO_WHY = "source data, the product .state and user-level agent config are read-only"
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash"})
INTERP = re.compile(r"python[\d.]*|pypy[\d.]*|perl[\d.]*|ruby[\d.]*|node(?:js)?|bun|deno|php[\d.]*|lua[\d.]*|luajit"
                    r"|awk|gawk|mawk|Rscript|julia|tclsh|expect")
# options whose quoted value is prose written by the agent, not a path (keep this list short and explicit)
FREE_TEXT = frozenset({"--note", "--evidence", "--accept", "--reason", "--title", "-m", "--message"})
# what each wrapper's options take as the next word
WRAP_OPTS = {
    "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"}, "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "-n", "-p", "-P", "-u"}, "taskset": {"-c"}, "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "stdbuf": {"-i", "-o", "-e"}, "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-T", "-U", "-R"},
    "doas": {"-u", "-C"}, "xargs": {"-I", "-P", "-L", "-d", "-E", "-a", "-s", "-n",
                                     "--eof", "--replace", "--max-args", "--max-lines",
                                     "--max-procs", "--max-chars", "--delimiter", "--arg-file"},
    "parallel": {"-j", "--jobs", "-I", "-d", "-a", "-S", "--arg-file", "--colsep", "-C", "-n", "-N", "-L"},
    "time": {"-f", "-o"},
    "exec": {"-a"}, "uv": {"--directory", "--project", "--config-file", "-p", "--python"},
    "run": {"--with", "--python", "-p", "--project", "--directory", "--extra", "--group", "--env-file"},
}
DOC_EXT = frozenset({".md", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".csv", ".tsv", ".log", ".rst", ".html",
                     ".htm", ".css", ".xml", ".sql", ".patch", ".diff", ".ini", ".cfg", ".conf", ".tex", ".bib", ".svg",
                     ".js", ".ts", ".tsx", ".jsx", ".mjs", ".c", ".h", ".cpp", ".rs", ".go", ".java", ".lock"})
PY_PATHS = re.compile(r"(?<![\w.~-])[\w.~-]*/[\w./~-]+")
_TILDE = re.compile(r"(?:^|(?<=[\s'\"=:(]))~(?=/)")
_NUMERIC = re.compile(r"[\d.]+[smhd]?|[\d,-]+|0x[0-9a-fA-F]+")
_SPEC = re.compile(r"%(?!%)[-+ #0-9.]*[a-zA-Z]")
_STACKARG = re.compile(r"[-+]\d+")
BUDGET = 60_000  # (word, directory) checks per command: about a second of the hook's ten
MAX_DIRS = 48  # directories one command may reach before it is called too complex


class _Refused(Exception):
    def __init__(self, hit: tuple[str, str]) -> None:
        super().__init__(hit[1])
        self.hit = hit


TOP = "\0top"  # what ``$(git rev-parse --show-toplevel)`` gives: the checkout the directory is in (``_toplevel``)


def _toplevel(cwd: str) -> str:
    # The checkout root of a directory: a LEVI worktree, levi-hub, the LEVI main checkout, or the workspace project.
    m = re.match(rf"{re.escape(str(PRODUCT))}/lab/worktrees/[^/]+|{re.escape(str(PRODUCT))}/lab/levi-hub(?=/|$)"
                 rf"|{re.escape(str(PRODUCT))}(?=/|$)|{re.escape(str(WORKSPACE))}/[^/]+", cwd)
    return m.group() if m else cwd


@functools.lru_cache(maxsize=1 << 16)
def _abs_at(word: str, cwd: str) -> str:
    # a leading ``?`` marks a directory the guard only suspects (see ``_E.unknown``): the path is read from the rest
    cwd = cwd.removeprefix("?")
    if word.startswith(TOP):
        word = _toplevel(cwd) + word[len(TOP):]
    return os.path.normpath(os.path.join(cwd, os.path.expanduser(word)))


def _braces(word: str) -> list[str]:
    # the words a shell makes of `a{b,c}d`; more than 64 of them are refused, before they are made
    todo, out = [word], []
    while todo:
        w = todo.pop()
        m = re.search(r"\{([^{}]*,[^{}]*)\}", w)
        if m:
            todo += [w[:m.start()] + alt + w[m.end():] for alt in m.group(1).split(",")]
        else:
            out.append(w)
        if len(todo) + len(out) > 64:
            raise _Refused(_refuse("complex", "a brace list expands to more than 64 words: write the words out or "
                                   "put the command in a script file"))
    return out


_HERE = r"pwd(?:\s+-[LP])?|realpath(?:\s+\.)?|readlink\s+-f\s+\.|(?P<top>git\s+rev-parse\s+--show-toplevel)"
_EXPAND = re.compile(rf"\$\{{(\w+|[@*])(?:\[[^\]]*\])?(?::?[-=+?]([^{{}}]*))?\}}|\$([A-Za-z_]\w*|\d|[@*])|\$\(\s*(?:{_HERE})\s*\)"
                     rf"|`\s*(?:{_HERE.replace('?P<top>', '')})\s*`")


def _array_vals(raw: str) -> list[str]:
    inner = raw[1:-1].strip()
    if not inner:
        return []
    try:
        tokens = shlex.split(inner)
    except ValueError:
        tokens = inner.split()
    return [re.sub(r"^\[[^\]]*\]=", "", t) for t in tokens]


def _expansions(word: str, values: dict[str, set[str]]) -> list[str]:
    # The word with its parameter expansions replaced by what they may be: ``$PWD``, ``$(pwd)``, ``$(realpath .)`` the
    # directory the command runs in, ``$(git rev-parse --show-toplevel)`` its checkout (``TOP``), ``${X:-d}`` its
    # default, a name the values this command assigned it (at most 16 spellings).
    found = list(_EXPAND.finditer(word))
    if not found:
        return [word]

    def options(m: re.Match) -> list[str]:
        name = m.group(1) or m.group(3)
        if m.group("top") or "rev-parse" in m.group():
            return [TOP]
        if name is None or name == "PWD":
            return ["."]
        known = sorted(values.get(name, ()))
        return [*([m.group(2)] if m.group(2) else []), *known] or [m.group()]

    out = [word]
    for choice in itertools.islice(itertools.product(*map(options, found)), 16):
        parts, at = [], 0
        for m, text in zip(found, choice, strict=True):
            parts += [word[at:m.start()], text]
            at = m.end()
        out.append("".join(parts) + word[at:])
    return out


def _has_unknown_var(text: str, values: dict[str, set[str]], overflow: set[str]) -> bool:
    for m in _EXPAND.finditer(text):
        if m.group("top") or "rev-parse" in m.group():
            continue
        name = m.group(1) or m.group(3)
        if name is None or name == "PWD":
            continue
        if name in overflow or name not in values:
            return True
    return False


def _has_file_stdin(redirs: list[_R]) -> bool:
    return any((r.op == "<" and not r.target.proc) or r.op == "<&" for r in redirs)


_XARGS_UNSAFE = frozenset({
    "git", "sed", "parallel", "xargs", "kill", "pgrep", "pkill", "killall",
    "bun", "npm", "yarn", "pnpm", "npx",
})


def _parallel_shell(tail: list[_W]) -> bool:
    return any(any(ch.isspace() or ch in ";|&<>()$`" for ch in w.text) for w in tail)


def _unset_vars(atext: list[str], values: dict[str, set[str]], overflow: set[str]) -> set[str]:
    out: set[str] = set()
    done = False
    for a in atext:
        if not done and a == "--":
            done = True
            continue
        if not done and a.startswith("-"):
            continue
        m = re.fullmatch(r"([A-Za-z_]\w*)(?:\[[^\]]*\])?", a)
        if m:
            out.add(m.group(1))
            continue
        exps = _expansions(a, values)[1:]
        if _has_unknown_var(a, values, overflow) or not exps:
            return set(values)
        for e in exps:
            em = re.fullmatch(r"([A-Za-z_]\w*)(?:\[[^\]]*\])?", e)
            if not em:
                return set(values)
            out.add(em.group(1))
    return out


def _decl_bare_vars(verb: str, atext: list[str]) -> set[str]:
    if verb not in ("declare", "local", "typeset"):
        return set()
    out: set[str] = set()
    for a in atext:
        if a.startswith(("-", "+")) or "=" in a:
            continue
        if re.fullmatch(r"[A-Za-z_]\w*", a):
            out.add(a)
    return out


@functools.lru_cache(maxsize=1 << 14)
def _tokens(word: str) -> tuple[str, ...]:
    # the word, its brace expansions and the pieces of an option with a value (`--file=a:b,c`): each is read as a path
    spelled = _braces(word)
    return tuple(dict.fromkeys([word, *spelled, *(p for s in spelled for p in re.split(r"[=:,]", s) if p)]))


_WS_SPELLED = re.compile(r"(?:\./)*(?:LEVI/\.state|data_robot|online_rollout_data)(?:$|[/*?\[.\w-])")
_GLOB = re.compile(r"[*?\[]")
_RO_ROOTS = tuple(r.split("/") for r in (f"{WORKSPACE}/data_robot", f"{WORKSPACE}/online_rollout_data",
                                         f"{PRODUCT}/.state", f"{HOME}/.codex", f"{HOME}/.claude"))


def _glob_part(pat: str, name: str) -> bool:
    # one path part of a glob against one part of a read-only root (`online_rollout_data*` is a prefix there)
    if not _GLOB.search(pat):
        return pat == name or (name == "online_rollout_data" and pat.startswith(name))
    if name.startswith(".") and not pat.startswith((".", "[")):
        return False  # `*` does not match a dot file
    return fnmatch.fnmatchcase(name, pat) or fnmatch.fnmatchcase(name + "x", pat)


# Secret files by where they are (``SECRET`` names them when they are spelled out): a glob is checked against these.
_SECRET_FILES = tuple(str(p) for p in (
    HOME / ".codex" / "auth.json", HOME / ".netrc", HOME / ".git-credentials", HOME / ".ssh" / "id_rsa",
    HOME / ".ssh" / "id_ed25519", HOME / ".config" / "gh" / "hosts.yml", HOME / ".cache" / "huggingface" / "token",
    HOME / ".cache" / "huggingface" / "stored_tokens", PRODUCT / "lab" / "ri" / "ri-operator.key",
    PRODUCT / ".state" / "human.key"))
_SECRET_NAMES = (".env", ".env.local", ".env.production", ".credentials.json", ".git-credentials", ".netrc")


def _secret_glob(path: str) -> bool:
    # A glob (`.env*`, `~/.codex/*`, `lab/ri/*.key`) that can name a secret file: a dot-file glob that can be one of
    # the secret dot files in any directory, or one of the secret files of this machine.
    head, _, last = path.rpartition("/")
    if not _GLOB.search(path):
        return False
    if last.startswith(".") and not _GLOB.search(head) and any(_glob_part(last, n) for n in _SECRET_NAMES):
        return True
    parts = path.split("/")
    return any(len(f.split("/")) == len(parts) and all(_glob_part(p, n) for p, n in zip(parts, f.split("/"), strict=True))
               for f in _SECRET_FILES)


def _glob_hit(path: str) -> bool:
    # a glob (`LEVI/.sta*`, `~/.cl*/x`) that can name a read-only root or something inside it
    parts = path.split("/")
    return any(len(parts) >= len(root) and all(_glob_part(p, r) for p, r in zip(parts, root, strict=False))
               for root in _RO_ROOTS)


# A script (python, node, bun, deno, ruby, perl) that removes, writes, moves or copies a file, or runs a program that may.
_CODE_WRITES = re.compile(
    r"rmtree|unlink|os\.remove|write_text|write_bytes|open\([^)]{0,200}['\"][wa]|\.rename\(|os\.replace"
    r"|os\.(?:rmdir|removedirs|renames|truncate|system|exec|spawn|popen)|shutil\.(?:move|copy)|subprocess"
    r"|\.rmdir\(|(?<![\w.'\"])(?:remove|rmdir|removedirs|renames?|move|unlink|system)\("
    r"|\.(?:rm|rmdir|unlink|writeFile|appendFile|rename|copyFile|cp|truncate)(?:Sync)?\(|createWriteStream"
    r"|child_process|execSync|spawnSync|Bun\.(?:write|spawn)|Deno\.(?:remove|write\w*|rename|copyFile|run|Command)"
    r"|File\.(?:delete|unlink|write|rename)|FileUtils|Dir\.(?:rmdir|delete|unlink)|IO\.write"
    r"|Kernel\.system|Process\.(?:spawn|exec)|remove_tree|File::Path"
    r"|\bopen\s{0,8}\(?\s{0,8}(?:my\s{1,8})?[$\w]{0,40}\s{0,8},\s{0,8}['\"]\s{0,8}[>+]"
)
# perl and ruby call system, exec, rename and rmdir without parentheses in any position (``die if system "rm", ...``),
# so in their scripts the word itself counts, unless it sits in a string or a regex (``"system"``, ``/system/``)
_PERL_WRITES = re.compile(
    r"(?:(?<![\w.'\"$@%/:])|(?<=CORE::)|(?<=Kernel::))(?:system|exec|rename|rmdir)\b(?:(?![\w'\"/:])|(?=['\"]))"
)


@functools.lru_cache(maxsize=256)
def _writes(verb: str, text: str) -> bool:
    return bool(_CODE_WRITES.search(text) or (verb.startswith(("perl", "ruby")) and _PERL_WRITES.search(text)))
_STRINGS = re.compile(r"""(['"])([^'"\s]{1,200})\1""")  # a string with a space or a newline is prose, not a path


@functools.lru_cache(maxsize=256)
def _code_paths(verb: str, text: str) -> tuple[str, ...]:
    # The path-like tokens and string literals of a script that removes or writes something (empty when it does
    # not): ``shutil.rmtree('.state')`` and ``glob('.state/*.tmp')`` name their paths in strings.
    if not _writes(verb, text):
        return ()
    strings = (m.group(2) for m in _STRINGS.finditer(text))
    return tuple(dict.fromkeys([*PY_PATHS.findall(text), *filter(_path_literal, strings)]))


def _path_literal(s: str) -> bool:
    # A literal that starts with ``*``, ``?`` or ``.*`` (``'.*?foo'``, ``'**/*.json'``) or is a bare ``[...]`` class is a
    # regex or a pattern for any folder, not a path: ``glob('.s*/x')`` names one, ``re.compile('.*')`` does not.
    return not (s.startswith(("*", "?", ".*")) or (s.startswith("[") and "/" not in s))


_SCRIPT_SHELL = re.compile(
    r"os\.(?:system|popen|exec\w*|spawn\w*|execute)|subprocess|pty\.spawn"
    r"|from\s+(?:os|pty)\s+import\b|CORE::(?:system|exec)"
    r"|child_process|execSync|execFileSync|spawnSync|execFile\s*\(|Bun\.spawn|Deno\.(?:run|Command)"
    r"|Kernel\.(?:system|exec)|Process\.(?:spawn|exec)|IO\.popen|Open3|io\.popen|shell_exec|passthru|proc_open"
    r"|(?<![\w.'\"])(?:system|popen|spawn)\s*\(|\$`[^`]+`"
)
_PERL_SHELL = re.compile(
    r"(?<![\w.'\"$@%/:])(?:(?:CORE|Kernel)?::)?(?:system|exec)\b(?:(?![\w'\"/:])|(?=['\"]))"
    r"|(?<![\w.'\"$@%/:])(?:qx|%x)\s*[^\w\s]|`[^`]+`"
)
_PHP_SHELL = re.compile(r"(?<![\w.'\"])exec\s*\(|`[^`]+`")
_SCRIPT_ESC = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|[xu]\{[0-9a-fA-F]{1,8}\}|[0-7]{1,3}|.)")
_PERL_Q = re.compile(r"(?<![\w$@%])q[qxw]?\s*([^\w\s=])")
_RUBY_PCT = re.compile(r"(?<![\w$@%])%[qQxwWr]?([^\w\s])")
_DELIM_PAIRS = {"(": ")", "{": "}", "[": "]", "<": ">"}
_CONCAT_GAP = re.compile(r"[\s()]*(?:(?:\+|\.\.|\.)[\s()]*)?")
_LIST_GAP = re.compile(r"[\s\[\]{}()]*,[\s\[\]{}()]*?(?:(?:args|cmd)\s*:[\s\[\]{}()]*)?|[\s\]\)]*\+[\s\[\(]*")
_REGEX_BEFORE = frozenset("=(,;![{:?&|+-*~")


_LANG_PREFIXES = (("python", "py"), ("pypy", "py"), ("perl", "perl"), ("ruby", "ruby"), ("php", "php"), ("lua", "lua"))


def _script_lang(verb: str) -> str:
    if verb in ("awk", "gawk", "mawk", "nawk"):
        return "awk"
    return next((lang for pref, lang in _LANG_PREFIXES if verb.startswith(pref)), "js")


@functools.lru_cache(maxsize=256)
def _script_runs_shell(verb: str, text: str) -> bool:
    if _SCRIPT_SHELL.search(text):
        return True
    lang = _script_lang(verb)
    if lang in ("perl", "ruby") and _PERL_SHELL.search(text):
        return True
    return bool(lang == "php" and _PHP_SHELL.search(text))


def _decode_hex_escape(g: str) -> str:
    if g.startswith(("x{", "u{")) and g.endswith("}"):
        code = int(g[2:-1], 16)
        return chr(code) if code <= 0x10FFFF else g
    if (g.startswith("x") and len(g) == 3) or (g.startswith("u") and len(g) == 5) or (g.startswith("U") and len(g) == 9):
        code = int(g[1:], 16)
        return chr(code) if code <= 0x10FFFF else g
    return _ANSI.get(g, g)


def _decode_escape(m: re.Match[str]) -> str:
    g = m.group(1)
    if g[0] in ("x", "u", "U"):
        return _decode_hex_escape(g)
    if g[0] in "01234567":
        return chr(int(g, 8) & 0xFF)
    return _ANSI.get(g, g)


def _decode_script_str(raw: str) -> str:
    return _SCRIPT_ESC.sub(_decode_escape, raw) if "\\" in raw else raw


def _skip_fstring_expr(text: str, start: int) -> int:
    j, n, depth = start + 1, len(text), 1
    while j < n and depth > 0:
        ch = text[j]
        if ch == "\\" and j + 1 < n:
            j += 2
        elif ch in ("'", '"'):
            q = text[j:j + 3] if text[j:j + 3] == ch * 3 else ch
            _, j = _scan_quoted(text, j, q, False)
        elif ch == "{":
            depth += 1
            j += 1
        elif ch == "}":
            depth -= 1
            j += 1
        else:
            j += 1
    return j


def _scan_quoted(text: str, start: int, quote: str, fstring: bool) -> tuple[str | None, int]:
    j, n, qlen = start + len(quote), len(text), len(quote)
    while j < n:
        if text[j] == "\\" and j + 1 < n:
            j += 2
        elif fstring and text[j] == "{":
            j = j + 2 if j + 1 < n and text[j + 1] == "{" else _skip_fstring_expr(text, j)
        elif text.startswith(quote, j):
            return _decode_script_str(text[start + qlen:j]), j + qlen
        else:
            j += 1
    return None, n


def _scan_delim(text: str, body_start: int, open_ch: str) -> tuple[str | None, int]:
    close_ch = _DELIM_PAIRS.get(open_ch, open_ch)
    paired = close_ch != open_ch
    j, n, depth = body_start, len(text), 1
    while j < n:
        ch = text[j]
        if ch == "\\" and j + 1 < n:
            j += 2
        elif paired and ch == open_ch:
            depth += 1
            j += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return _decode_script_str(text[body_start:j]), j + 1
            j += 1
        else:
            j += 1
    return None, n


def _scan_lua_long(text: str, start: int) -> tuple[str | None, int]:
    j = start + 1
    while j < len(text) and text[j] == "=":
        j += 1
    if j >= len(text) or text[j] != "[":
        return None, start
    close = "]" + ("=" * (j - start - 1)) + "]"
    end = text.find(close, j + 1)
    if end < 0:
        return None, len(text)
    return text[j + 1:end], end + len(close)


def _skip_comment(text: str, i: int, lang: str) -> int:
    ch = text[i]
    if ch == "#" and lang in ("py", "perl", "ruby", "php", "awk") and (i == 0 or text[i - 1] != "$"):
        nl = text.find("\n", i)
        return len(text) if nl < 0 else nl + 1
    if lang in ("js", "php") and text.startswith("//", i):
        nl = text.find("\n", i)
        return len(text) if nl < 0 else nl + 1
    if lang in ("js", "php") and text.startswith("/*", i):
        end = text.find("*/", i + 2)
        return len(text) if end < 0 else end + 2
    if lang == "lua" and text.startswith("--", i):
        if text.startswith("[", i + 2):
            _, end = _scan_lua_long(text, i + 2)
            if end > i + 2:
                return end
        nl = text.find("\n", i)
        return len(text) if nl < 0 else nl + 1
    return i


_REGEX_KW = (
    "return", "match", "split", "if", "unless", "while", "until", "elsif",
    "and", "or", "not", "print", "puts", "warn", "die", "when",
)


def _regex_prefix(prev: str, lang: str) -> tuple[bool, bool]:
    subst = lang == "perl" and bool(re.search(r"(?<![\w$@%])(?:s|tr|y)$", prev))
    if subst or (lang == "perl" and bool(re.search(r"(?<![\w$@%])m$", prev))):
        return True, subst
    if not prev or prev[-1] in _REGEX_BEFORE:
        return True, False
    is_kw = any(prev.endswith(kw) and (len(prev) == len(kw) or not prev[-len(kw) - 1].isalnum()) for kw in _REGEX_KW)
    return is_kw, False


def _scan_regex_body(text: str, i: int, limit: int, subst: bool) -> int:
    j, in_cls = i + 1, False
    while j < limit:
        ch = text[j]
        if ch == "\\" and j + 1 < limit:
            j += 2
        elif ch == "[" and not in_cls:
            in_cls, j = True, j + 1
        elif ch == "]" and in_cls:
            in_cls, j = False, j + 1
        elif ch == "/" and not in_cls:
            if not subst:
                return j + 1
            subst, j = False, j + 1
        elif ch == "\n":
            return i
        else:
            j += 1
    return i


def _skip_regex(text: str, i: int, lang: str) -> int:
    if lang not in ("js", "perl", "ruby") or text[i] != "/":
        return i
    limit = min(len(text), i + 256)
    if text.find("/", i + 1, limit) < 0:
        return i
    ok, subst = _regex_prefix(text[max(0, i - 24):i].rstrip(), lang)
    return _scan_regex_body(text, i, limit, subst) if ok else i


def _is_py_fstring(text: str, i: int, lang: str) -> bool:
    if lang != "py" or i == 0:
        return False
    k = i - 1
    while k >= 0 and text[k] in "fFrRbBuU":
        k -= 1
    prefix = text[k + 1:i].lower()
    return "f" in prefix and (k < 0 or not (text[k].isalnum() or text[k] == "_"))


def _scan_lang_delim(text: str, i: int, lang: str) -> tuple[tuple[int, int, str] | None, int]:
    ch = text[i]
    if lang == "lua" and ch == "[":
        val, end = _scan_lua_long(text, i)
        if end > i:
            return ((i, end, val) if val is not None else None), end
    rx = _PERL_Q if lang == "perl" and ch == "q" else (_RUBY_PCT if lang == "ruby" and ch == "%" else None)
    m = rx.match(text, i) if rx is not None else None
    if m is not None:
        val, end = _scan_delim(text, m.end(), m.group(1))
        return ((i, end, val) if val is not None else None), end
    return None, i + 1


def _next_script_token(text: str, i: int, lang: str) -> tuple[tuple[int, int, str] | None, int]:
    after = _skip_comment(text, i, lang)
    if after > i:
        return None, after
    after = _skip_regex(text, i, lang)
    if after > i:
        return None, after
    ch = text[i]
    if ch in ("'", '"', "`"):
        quote = text[i:i + 3] if ch != "`" and text[i:i + 3] == ch * 3 else ch
        val, end = _scan_quoted(text, i, quote, _is_py_fstring(text, i, lang))
        return ((i, end, val) if val is not None else None), end
    return _scan_lang_delim(text, i, lang)


def _script_string_tokens(text: str, lang: str) -> list[tuple[int, int, str]]:
    tokens: list[tuple[int, int, str]] = []
    i, n = 0, len(text)
    while i < n:
        tok, i = _next_script_token(text, i, lang)
        if tok is not None:
            tokens.append(tok)
    return tokens


def _fold_concat(text: str, tokens: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    merged: list[tuple[int, int, str]] = []
    i, n = 0, len(tokens)
    while i < n:
        start, end, parts = tokens[i][0], tokens[i][1], [tokens[i][2]]
        j = i + 1
        while j < n and _CONCAT_GAP.fullmatch(text[end:tokens[j][0]]):
            parts.append(tokens[j][2])
            end = tokens[j][1]
            j += 1
        merged.append((start, end, "".join(parts)))
        i = j
    return merged


def _join_list_runs(text: str, tokens: list[tuple[int, int, str]]) -> list[str]:
    out: list[str] = []
    i, n = 0, len(tokens)
    while i < n:
        run = [tokens[i][2]]
        end = tokens[i][1]
        j = i + 1
        while j < n and _LIST_GAP.fullmatch(text[end:tokens[j][0]]):
            run.append(tokens[j][2])
            end = tokens[j][1]
            j += 1
        if len(run) > 1:
            out.append(" ".join(shlex.quote(x) for x in run))
        i = j
    return out


@functools.lru_cache(maxsize=256)
def _script_strings(verb: str, text: str) -> tuple[str, ...]:
    tokens = _script_string_tokens(text, _script_lang(verb))
    if not tokens:
        return ()
    merged = _fold_concat(text, tokens)
    out = [t[2] for t in tokens if t[2]]
    out += [t[2] for t in merged if t[2]]
    out += _join_list_runs(text, merged)
    return tuple(dict.fromkeys(out))


_PY_C = re.compile(r"-[bBdEiIOPqsSuvx]*c")  # ``-c``, or flags that end in it (``-bc``, ``-Ic``, ``-Pc``, ``-uc``), not ``-Wonce`` / ``-Xtracemalloc``
_PY_C_ATT = re.compile(r"-[bBdEiIOPqsSuvx]*c(.+)", re.DOTALL)
_PY_VAL = re.compile(r"-[bBdEiIOPqsSuv]*[WX]")
_E_FLAG = re.compile(r"-[0-9a-zA-Z]*[eE]|--eval|-p|--print")  # node/bun -e/-p, perl -e/-ne/-E/-0777e, ruby -e
_E_ATT = re.compile(r"(?:--eval=|--print=|-[0-9a-zA-Z]*[eE])(.+)", re.DOTALL)
_PHP_R = re.compile(r"-[a-zA-Z]*[rRBE]")
_PHP_R_ATT = re.compile(r"-[a-zA-Z]*[rRBE](.+)", re.DOTALL)


_IN_PLACE = re.compile(r"-[0-9lnpaswW]*i.*")  # perl and ruby ``-i``, ``-pi``, ``-i.bak``: the files named are rewritten


def _in_place(verb: str, atext: list[str]) -> bool:
    return verb.startswith(("perl", "ruby")) and any(_IN_PLACE.fullmatch(a) for a in atext)


def _inline_py(atext: list[str]) -> list[str]:
    k, n = 0, len(atext)
    while k < n:
        a = atext[k]
        if a in ("--", "-") or not a.startswith("-"):
            return []
        if _PY_VAL.fullmatch(a) or a == "--check-hash-based-pycs":
            k += 2
            continue
        if a == "-m" or a.startswith("-m"):
            return []
        if _PY_C.fullmatch(a) and k + 1 < n:
            return [atext[k + 1]]
        m = _PY_C_ATT.fullmatch(a)
        if m:
            return [m.group(1)]
        k += 1
    return []


_DENO_EVAL_VAL = frozenset({"--ext", "-c", "--config", "--import-map", "--lock", "--v8-flags", "--cert", "--seed", "--location", "--log-level", "--preload"})


def _inline_deno(atext: list[str]) -> list[str]:
    pos = next((k for k, a in enumerate(atext) if not a.startswith("-")), -1)
    if pos < 0 or atext[pos] != "eval":
        return []
    k, n = pos + 1, len(atext)
    while k < n:
        a = atext[k]
        if a == "--":
            return [atext[k + 1]] if k + 1 < n else []
        if a in _DENO_EVAL_VAL:
            k += 2
            continue
        if not a.startswith("-"):
            return [a]
        k += 1
    return []


def _inline_awk(atext: list[str]) -> list[str]:
    out: list[str] = []
    k, n = 0, len(atext)
    while k < n:
        a = atext[k]
        if a == "--":
            return out or ([atext[k + 1]] if k + 1 < n else [])
        if a in ("-F", "-v", "-f", "-i"):
            k += 2
            continue
        if a in ("-e", "--source") and k + 1 < n:
            out.append(atext[k + 1])
            k += 2
            continue
        if not a.startswith("-"):
            return out or [a]
        k += 1
    return out


def _inline_multi(atext: list[str], flag: re.Pattern[str], attached: re.Pattern[str], takes_val: set[str]) -> list[str]:
    out: list[str] = []
    k, n = 0, len(atext)
    while k < n:
        a = atext[k]
        if a == "--":
            break
        if a in takes_val:
            k += 2
            continue
        if flag.fullmatch(a) and k + 1 < n:
            out.append(atext[k + 1])
            k += 2
            continue
        m = attached.fullmatch(a)
        if m:
            out.append(m.group(1))
        k += 1
    return out


def _inline_code(verb: str, atext: list[str], data: set[int]) -> list[str]:
    # The words an interpreter runs as code: python's ``-c``, perl/ruby/node/lua ``-e``, php ``-r/-R/-B/-E``,
    # deno ``eval``, awk program; with a script file or module the rest is its arguments.
    lang = _script_lang(verb)
    if lang == "py":
        out = _inline_py(atext)
    elif verb == "deno":
        out = _inline_deno(atext)
    elif lang == "awk":
        out = _inline_awk(atext)
    elif lang == "php":
        out = _inline_multi(atext, _PHP_R, _PHP_R_ATT, {"-c", "-d", "-f"})
    else:
        val_opts = {
            "perl": {"-I"},
            "ruby": {"-I", "-r", "-C", "-E"},
            "lua": {"-l"},
        }.get(lang, {"-r", "--require", "--import", "--loader"})
        out = _inline_multi(atext, _E_FLAG, _E_ATT, val_opts)
    if out:
        return out
    if any(not a.startswith("-") for a in atext):
        return []
    return [a for k, a in enumerate(atext) if k not in data]
def _lines(text: str) -> list[str]:
    # The lines of a text, a line that ends in an odd number of backslashes joined to the next.
    out: list[str] = []
    joined = None
    for line in text.split("\n"):
        line = line if joined is None else f"{joined}\n{line}"
        if (len(line) - len(line.rstrip("\\"))) % 2:
            joined = line
        else:
            out.append(line)
            joined = None
    return out + ([joined] if joined is not None else [])


def _prose(text: str) -> bool:
    return any(ch.isspace() for ch in text)


def _unescape(text: str) -> str:
    text = text.replace("\\0", "\x00").replace("\\x00", "\x00")
    return re.sub(r"\\([ntrabefv\\'\"])", lambda m: _ANSI[m.group(1)], text)


def _echo_text(args: list[str]) -> str:
    rest = list(args)
    escapes = False
    while rest and re.fullmatch(r"-[neE]+", rest[0]):
        escapes = escapes or "e" in rest[0]
        rest.pop(0)
    text = " ".join(rest)
    return _unescape(text) if escapes else text


def _printf_text(args: list[str]) -> str:
    # What ``printf FORMAT ARGS`` writes, close enough to read it as a script.
    if not args:
        return ""
    fmt, rest = _unescape(args[0]), iter(args[1:])
    out, left = [], len(args) - 1
    specs = len(_SPEC.findall(fmt))
    for _ in range(1 + (-(-left // specs) if specs else 0)):
        out.append(_SPEC.sub(lambda m: next(rest, ""), fmt).replace("%%", "%"))
    return "".join(out)


def _wrapper_step(name: str, o: str, takes: set) -> int:
    # Words an option of a wrapper takes: itself and its value.
    if o in takes:
        return 2
    if name == "env" and re.fullmatch(r"-[a-zA-Z]+", o):  # a cluster: -iC DIR, -CDIR, -uX
        for j, ch in enumerate(o[1:], 1):
            if ch in "CuS":
                return 1 if o[j + 1:] else 2
    return 1


def _env_option(texts: list[str], i: int, step: int) -> tuple[str, object] | None:
    # What ``env`` option ``texts[i]`` sets: ("chdir", (word index, attached text)) or ("split", string).
    o, n = texts[i], len(texts)
    if o in ("-C", "--chdir") or (re.fullmatch(r"-[a-zA-Z]*C", o) and step == 2):
        return "chdir", ((i + 1, None) if i + 1 < n else None)
    if o.startswith("--chdir="):
        return "chdir", (i, o.split("=", 1)[1])
    if re.fullmatch(r"-[a-zA-Z]*C.+", o):  # -CDIR
        return "chdir", (i, o.split("C", 1)[1])
    if o in ("-S", "--split-string") and i + 1 < n:
        return "split", texts[i + 1]
    return None


def _unwrap(texts: list[str]) -> tuple[int, tuple[int, str | None] | None, list[str]]:
    # Index of the command word behind assignments and wrappers (``env``, ``nice`` ... and their options), the
    # directory of ``env -C`` (the index of the word that holds it, and its text when attached to the option), and the
    # strings of ``env -S``.
    i, chdir, split, n = 0, None, [], len(texts)
    while i < n:
        name = Path(texts[i]).name
        if _ASSIGN.match(texts[i]):
            i += 1
            continue
        if name not in WRAPPERS:
            break
        i += 1
        takes = WRAP_OPTS.get(name, set())
        while i < n and (texts[i].startswith("-") or _NUMERIC.fullmatch(texts[i])):
            step = _wrapper_step(name, texts[i], takes)
            got = _env_option(texts, i, step) if name == "env" else None
            if got and got[0] == "chdir":
                chdir = got[1]
            elif got:
                split.append(got[1])
            i += step
    return i, chdir, split


def _kill_hit(verb: str, args: list[str]) -> tuple[str, str] | None:
    if verb in ("pkill", "killall") or (verb == "pgrep" and any(
            a in ("-f", "--full") or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a) for a in args)):
        return _refuse("kill-f", "pkill / killall / pgrep -f match other people's and the robot's processes on this "
                       "shared account: take the PID from `ss -ltnp` and stop only your own process")
    if verb == "kill":
        rest, opts_done = args, False
        if rest and re.fullmatch(r"-(?:\d+|[A-Z]+[A-Z0-9+-]*|s|n)", rest[0]):
            rest = rest[2:] if rest[0] in ("-s", "-n") else rest[1:]
        for a in rest:
            if a == "--":
                opts_done = True
            elif re.fullmatch(r"-\d+", a) or (opts_done and a.startswith("-")):
                return _refuse("kill-f", "kill of a process group or of -1 reaches every process of the shared "
                               "account: stop only your own PID")
    return None


def _push_hit(seg: list[str], args: list[str]) -> tuple[str, str] | None:
    if _is_deploy_push(seg):
        if any(a in ("--force", "-f", "--force-with-lease") or a.startswith("+") for a in args):
            return _refuse("push", "never force-push")
        return None
    g = _git_sub(seg)
    if g and g[0] == "push":
        if any(a == "-f" or a.startswith(("--force", "+")) for a in g[1]):
            return _refuse("push", "never force-push")
        return _refuse("push", "push LEVI only through lab/levi-hub/deploy_push.sh (R19); other repositories are "
                       "pushed by the user")
    if g and g[0] == "config" and _config_write(g[1]):
        return _refuse("push", "do not change git config or the author identity (reading it is fine)")
    return None


def _verb_hit(seg: list[str]) -> tuple[str, str] | None:
    # What a command is, wherever it runs: bun-only, kill-f, push, git config (``seg`` without wrappers).
    verb, args = Path(seg[0]).name, seg[1:]
    if verb in ("npm", "yarn", "pnpm", "npx"):
        return _refuse("bun-only", "this repository uses bun only (LEVI/.runtime/bun-linux-x64/bun)")
    return _kill_hit(verb, args) or _push_hit(seg, args)


def _is_deploy_push(seg: list[str]) -> bool:
    verb, args = Path(seg[0]).name, seg[1:]
    return verb == "deploy_push.sh" or seg[0].endswith("/deploy_push.sh") or (
        verb in ("bash", "sh") and bool(args) and args[0].endswith("deploy_push.sh"))


def _shell_kind(args: list[_W]) -> tuple[str, _W | None]:
    # How a shell is used: ``c`` (the string after -c), ``file`` (a script) or ``stdin`` (it reads its script).
    i, c_mode, s_mode = 0, False, False
    while i < len(args):
        a = args[i].text
        if a == "--":
            i += 1
            break
        if a in ("-o", "-O", "+o", "+O", "--rcfile", "--init-file"):
            i += 2
        elif a.startswith(("--", "+")) or a == "-":
            i += 1
        elif a.startswith("-") and len(a) > 1:
            c_mode, s_mode = c_mode or "c" in a[1:], s_mode or "s" in a[1:]
            i += 1
        else:
            break
    rest = args[i:]
    if c_mode:
        return "c", (rest[0] if rest else None)
    return ("file", rest[0]) if rest and not s_mode else ("stdin", None)


def _exits(node: tuple) -> bool:
    # The command ends the shell: ``exit``, or a group whose last command does.
    k = node[0]
    if k == "simple":
        # ``return`` outside a function is an error bash goes on after, and the guard does not track functions
        return bool(node[2]) and node[2][0].text == "exit"
    if k == "group":
        return _exits(node[1])
    if k == "list":
        return bool(node[1]) and _exits(node[1][-1][0])
    return k == "andor" and _exits(node[2][-1][1] if node[2] else node[1])


_STDIN_DEVS = frozenset({None, "-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"})
_INTERP_VAL_OPTS = {
    "js": frozenset({"-r", "--require", "--import", "--loader", "--experimental-loader", "-C", "--conditions",
                     "--env-file", "--env-file-if-exists", "--max-old-space-size", "--inspect", "--inspect-brk",
                     "--title", "--redirect-warnings", "--cpu-prof-dir", "--heap-prof-dir", "--ext", "-c", "--config",
                     "--import-map", "--lock", "--v8-flags", "--preload"}),
    "perl": frozenset({"-I", "-x"}),
    "ruby": frozenset({"-I", "-r", "-C", "-E", "-K", "-F", "-W"}),
    "php": frozenset({"-d", "-c", "-z"}),
    "lua": frozenset({"-l"}),
}
_INTERP_INLINE_OPTS = {
    "js": frozenset({"-e", "--eval", "-p", "--print"}),
    "perl": frozenset({"-e", "-E"}),
    "ruby": frozenset({"-e"}),
    "php": frozenset({"-r", "-R", "-B", "-E", "-F"}),
    "lua": frozenset({"-e"}),
}


def _interp_first_operand(verb: str, rest: list[str]) -> tuple[bool, str | None]:
    lang = _script_lang(verb)
    val_opts = _INTERP_VAL_OPTS.get(lang, frozenset())
    inline_opts = _INTERP_INLINE_OPTS.get(lang, frozenset())
    k, n = 0, len(rest)
    if verb == "deno" and k < n and rest[k] == "run":
        k += 1
    while k < n:
        a = rest[k]
        if a == "--":
            return False, (rest[k + 1] if k + 1 < n else None)
        if a in val_opts:
            k += 2
            continue
        if a in inline_opts:
            return True, None
        if a == "-" or not a.startswith("-"):
            return False, a
        k += 1
    return False, None


def _stdin_interp(node: tuple) -> tuple[str, list[str]]:
    # The interpreter (python, node ...) a simple command runs on a script it reads from stdin and, for python, the
    # words that may be its sys.argv, else the empty string.
    texts = [w.text for w in node[2]]
    i, _c, _s = _unwrap(texts)
    if i >= len(texts) or not INTERP.fullmatch(Path(texts[i]).name):
        return "", []
    verb, rest = Path(texts[i]).name, texts[i + 1:]
    if verb.startswith(("python", "pypy")):
        # python's options are not parsed (``-E``, ``-uW ignore``, ``--``): every word may be the script's argv
        code = bool(_inline_py(rest))
        return ("", []) if code else (verb, [t for w in node[2][i + 1:] for t in (w.text, *_stand_in(w))])
    has_inline, first = _interp_first_operand(verb, rest)
    if has_inline:
        return "", []
    return (verb, [t for w in node[2][i + 1:] for t in (w.text, *_stand_in(w))]) if first in _STDIN_DEVS else ("", [])


def _stdin_shell(node: tuple) -> bool:
    texts = [w.text for w in node[2]]
    i, _c, _s = _unwrap(texts)
    if i >= len(texts):
        return False
    verb = Path(texts[i]).name
    if verb in SHELLS:
        return _shell_kind(node[2][i + 1:])[0] == "stdin"
    return verb in (".", "source") and texts[i + 1:i + 2] in (["/dev/stdin"], ["-"])


def _produced(node: tuple) -> list[str]:
    # The script text a pipe or a procsub carries out of ``node``: what its echo / printf write, its heredocs and
    # here-strings.
    out = []
    for s in _simples(node):
        texts = [w.text for w in s[2]]
        i, _c, _s = _unwrap(texts)
        if i < len(texts):
            verb = Path(texts[i]).name
            if verb == "echo":
                out.append(_echo_text(texts[i + 1:]))
            elif verb == "printf":
                out.append(_printf_text(texts[i + 1:]))
        for r in s[3]:
            if r.op in ("<<", "<<-"):
                out.append(r.body or "")
            elif r.op == "<<<":
                out.append(r.target.text)
    return out


LISTERS = {"find", "ls", "fd", "fdfind", "tree", "du", "realpath", "readlink"}


def _listed(node: tuple) -> list[str]:
    # The paths a listing command writes into a pipe come from under its operands: ``find DIR | xargs rm`` removes
    # what is in DIR, so DIR stands for them (``git ls-files DIR`` too).
    out = []
    for s in _simples(node):
        texts = [w.text for w in s[2]]
        i, _c, _s = _unwrap(texts)
        if i >= len(texts):
            continue
        verb, rest = Path(texts[i]).name, texts[i + 1:]
        if verb in LISTERS:
            out += _lister_names(verb, rest)
        elif verb == "git" and "ls-files" in rest:
            out += [a for a in rest if not a.startswith("-") and a != "ls-files"]
    return out


# secret files a listing below a relative folder can name in any project folder (the dot-env files, LEVI's human key
# and the RI operator key)
_RELATIVE_SECRETS = (".env", ".env.local", ".env.production", "human.key", "ri-operator.key")
# below a relative folder a project secret may sit at any of its tails (``lab`` may be LEVI/lab, below which
# ri/ri-operator.key is); one in the home folder is reached from ``~`` or ``/``, not from the workspace
_SECRET_TAILS = tuple(sorted({*_RELATIVE_SECRETS, *("/".join(f.split("/")[k:]) for f in _SECRET_FILES
                                                    if f.startswith(str(PRODUCT) + "/")
                                                    for k in range(len(PRODUCT.parts), len(f.split("/"))))}))
_FD_VALUE = {"-t", "--type", "-e", "--extension", "-E", "--exclude", "-d", "--max-depth", "--min-depth", "--exact-depth",
             "-S", "--size", "-c", "--color", "-j", "--threads", "--changed-within", "--changed-before", "-o", "--owner",
             "--base-directory", "--path-separator", "--search-path", "--max-results", "--ignore-file", "--newer",
             "--older", "--batch-size", "--format", "--and", "--max-buffer-time", "--changed-after",
             "--change-newer-than", "--change-older-than"}
_FD_FLAGS = {"--hidden", "--no-ignore", "--unrestricted", "--case-sensitive", "--ignore-case", "--glob", "--regex",
             "--fixed-strings", "--absolute-path", "--relative-path", "--list-details", "--follow", "--full-path",
             "--print0", "--no-ignore-vcs", "--no-ignore-parent", "--one-file-system", "--prune", "--show-errors",
             "--quiet", "--strip-cwd-prefix", "--no-require-git", "--no-follow", "--no-hidden", "--no-global-ignore-file"}
# patterns the guard reads exactly: a glob without ``[ ] \ { }`` (fnmatch reads it as find does), a regex of
# plain characters and anchors; any other pattern may let every name through
_PLAIN_GLOB = re.compile(r"[^\[\]\\{}]*")
_PLAIN_RE = re.compile(r"\^?(?:[\w-]|\\?\.)*\$?")
_FD_KEEP = {"-e": "ext", "--extension": "ext", "--search-path": "dir", "--base-directory": "base"}
_FD_EXEC = {"-x", "--exec", "-X", "--exec-batch"}


def _fd_exec_word(a: str) -> str | None:
    # The command word an -x / -X carries (``-xcat``, ``-Hx=cat``, ``--exec=cat``: cat; ``-x``, ``-Hx``: ""), None
    # when ``a`` is not one; in a cluster a flag that takes a value before it takes the rest (``-tx``: -t x).
    if a in _FD_EXEC:
        return ""
    for opt in ("--exec=", "--exec-batch="):
        if a.startswith(opt):
            return a[len(opt):]
    if not re.match(r"-[a-zA-Z0-9]", a):
        return None
    for j, c in enumerate(a[1:], start=2):
        if c in "xX":
            return a[j:].removeprefix("=")
        if "-" + c in _FD_VALUE or not c.isalnum():
            return None
    return None


def _fd_split(texts: list[str]) -> tuple[list[str], list[tuple[str, int, int]]]:
    # fd's own words and its -x / -X commands: a carried command (``-xcat``, ``--exec=cat``) is that one word, a
    # separate one runs to a lone ``;`` (or the end), and fd reads on after either (``fd -xcat -HI``: -HI is fd's).
    # A command is (its carried word, the span of its other words); the flags of ``-Hx`` before the x stay fd's.
    own: list[str] = []
    runs: list[tuple[str, int, int]] = []
    k = 0
    while k < len(texts):
        a = texts[k]
        if a == "--":  # after it fd reads no option, -x included
            own += texts[k:]
            break
        word = _fd_exec_word(a)
        if word is None:
            own.append(a)
            k += 1
            continue
        pre = "" if a.startswith("--") else re.split(r"[xX]", a[1:], maxsplit=1)[0]
        own += ["-" + pre] if pre else []
        end = k + 1 if word else next((j for j in range(k + 1, len(texts)) if texts[j] == ";"), len(texts))
        runs.append((word, k + 1, end))
        k = end + 1 if not word else end
    return own, runs
_ALL_FLAG = re.compile(r"-[a-zA-Z0-9]*[aA][a-zA-Z0-9]*|--all|--almost-all")  # ls -1a, tree -a
_FD_HIDDEN = re.compile(r"-[a-zA-Z0-9]*[Hu][a-zA-Z0-9]*|--hidden|--unrestricted")


def _secret_under(folder: str) -> list[str]:
    # The secret files of this machine below a folder given from ``~`` or ``/`` (``find ~/.codex`` names auth.json).
    if not folder.startswith(("~", "/")):
        return []
    top = os.path.normpath(os.path.expanduser(folder)).rstrip("/") + "/"
    return [f for f in _SECRET_FILES if f.startswith(top)]


def _secret_reach(folder: str) -> list[str]:
    # Every secret file a listing below ``folder`` may reach at any depth, spelled as the listing writes it.
    top = folder.rstrip("/") + "/"
    if folder.startswith(("~", "/")):
        return [*_secret_under(folder), *(top + n for n in _RELATIVE_SECRETS)]
    return [top + t for t in _SECRET_TAILS]


def _folder_names(folder: str, hidden: bool) -> list[str]:
    top = folder.rstrip("/") + "/"
    return [folder, top + "*", *([top + ".*"] if hidden else []), *_secret_under(folder)]


def _fd_args(rest: list[str]) -> tuple[list[str], dict[str, list[str]], set[str]]:
    # fd's operands (pattern, folders), the values of -e / --search-path / --base-directory, and its other options
    # (its own words: ``_fd_split``).
    pos: list[str] = []
    got: dict[str, list[str]] = {"ext": [], "dir": [], "base": []}
    flags, k = set(), 0
    while k < len(rest):
        a = rest[k]
        if a == "--":  # after it every word is a pattern or a folder (``-- . DIR -e zzz``: -e and zzz are folders)
            pos += rest[k + 1:]
            break
        opt, eq, val = a.partition("=") if a.startswith("--") else (a, "", "")
        if re.fullmatch(r"-[a-zA-Z0-9]{2,}", a):  # a cluster (``-Hg``, ``-tx``): flags up to one that takes a value
            opt, eq, val = _fd_cluster(a, flags)
        elif a.startswith("--") and not eq and opt not in _FD_VALUE and opt not in _FD_FLAGS:
            flags.add("?")  # an option the guard does not know may take the next word
        if not eq and opt in _FD_VALUE:
            val, k = (rest[k + 1] if k + 1 < len(rest) else ""), k + 1
        if opt in _FD_KEEP:
            got[_FD_KEEP[opt]].append(val)
        elif a.startswith("-"):
            flags.add(opt)
        else:
            pos.append(a)
        k += 1
    return pos, got, flags


def _fd_cluster(a: str, flags: set[str]) -> tuple[str, str, str]:
    # The flags of a cluster go into ``flags``; a flag that takes a value takes the rest of it (``-tx``: -t x), or
    # the next word when it is last. Returned like a split ``--opt=value``.
    for j, c in enumerate(a[1:], start=2):
        if "-" + c in _FD_VALUE:
            rest = a[j:]
            return ("-" + c, "=" if rest else "", rest)
        flags.add("-" + c)
    return ("-" + a[-1], "", "")


def _fd_match(path: str, pattern: str, flags: set[str], exts: list[str]) -> bool:
    # fd lets a name through when its pattern finds it (a regex, or a glob with -g; on the whole path with -p) and
    # it ends in one of the -e extensions.
    name = path.rpartition("/")[2]
    if exts and not any(name.lower().endswith("." + e.lstrip(".").lower()) for e in exts):
        return False
    if not pattern or flags & {"?", "-p", "--full-path"}:  # -p matches the absolute path
        return True
    if flags & {"-g", "--glob"}:
        return _glob_keeps(name, pattern, True)  # -i / --ignore-case: read as ignoring case
    return not _PLAIN_RE.fullmatch(pattern) or re.search(pattern, name, re.IGNORECASE) is not None


def _fd_names(rest: list[str]) -> list[str]:
    # What fd writes: the paths below its folders, and the secret files there that its pattern and -e let through
    # (``fd operator lab`` names lab/ri/ri-operator.key).
    pos, got, flags = _fd_args(_fd_split(rest)[0])
    pattern = pos[0] if pos else ""
    filtered = bool(got["ext"]) or bool(re.sub(r"[.*?^$+]", "", pattern)) or "?" in flags
    hidden = not filtered and any(_FD_HIDDEN.fullmatch(f) for f in flags)
    base = got["base"][-1].rstrip("/") if got["base"] else ""
    out = []
    for d in pos[1:] + got["dir"] or ["."]:
        if base and not d.startswith(("/", "~")):
            d = base if d == "." else f"{base}/{d}"
        reach = _secret_reach(d) if filtered else _secret_under(d)
        out += [*_folder_names(d, hidden), *(c for c in reach if _fd_match(c, pattern, flags, got["ext"]))]
    return out


def _lister_names(verb: str, rest: list[str]) -> list[str]:
    # What a listing command writes: ls the names in its folders (``*``, ``.*`` with -a), find what its tests let
    # through, fd / tree / du the paths below their folders, realpath / readlink their operands.
    hidden = any(_ALL_FLAG.fullmatch(a) for a in rest)
    if verb == "find":
        return _find_names(rest)
    if verb in ("fd", "fdfind"):
        return _fd_names(rest)
    ops = [a for a in rest if not a.startswith("-")]
    if verb == "ls":  # a folder operand (or none) lists the names inside it; a glob or -d prints the operands
        hidden = hidden or any(re.fullmatch(r"-[a-zA-Z0-9]*f[a-zA-Z0-9]*", a) for a in rest)
        inside = not any(re.fullmatch(r"-[a-zA-Z0-9]*d[a-zA-Z0-9]*", a) for a in rest) and (
            not ops or any(not _GLOB.search(a) for a in ops))
        return [*ops, *(["*", *([".*"] if hidden else [])] if inside else [])]
    if verb in ("tree", "du"):
        return [n for d in (ops or ["."]) for n in _folder_names(d, hidden)]
    return ops


_FIND_NAME = {"-name", "-iname"}
_FIND_PATH = {"-path", "-ipath", "-wholename", "-iwholename"}
_FIND_REGEX = {"-regex", "-iregex"}


def _find_excluded(rest: list[str], j: int) -> bool:
    # The test at ``j`` names what the find leaves out: it is negated an odd number of times (``! -path P``), or it
    # is ``-path P -prune -o ...`` (without ``-o`` a pruned match is itself printed).
    k = j
    while k > 0 and rest[k - 1] in ("!", "-not"):
        k -= 1
    # a parenthesised ``\( -path P -prune \) -o`` is not read as an exclusion: a ``!`` before the group turns it around
    return (j - k) % 2 == 1 or (rest[j + 2:j + 3] == ["-prune"] and rest[j + 3:j + 4] in (["-o"], ["-or"]))


def _find_tests(rest: list[str], kept: list[int], kinds: set[str]) -> list[tuple[str, bool]]:
    # The patterns of the kept tests of these kinds, with whether they ignore case; a pattern of wildcards only
    # (``-name '*'``, ``-regex '.*'``) lets everything through, like no test.
    return [(rest[j + 1], rest[j].startswith("-i")) for j in kept
            if rest[j] in kinds and re.sub(r"[*?./]", "", rest[j + 1])]


def _glob_keeps(name: str, pattern: str, icase: bool) -> bool:
    return not _PLAIN_GLOB.fullmatch(pattern) or _find_match(name, pattern, icase)


# find's expression, parsed by its grammar: ``,`` binds loosest, then -o, then -a (or two words side by side), then
# ``!``; a primary takes the arguments its table gives, -exec / -ok run to their ``;`` or ``+``.
_FIND_ARG0 = {"-true", "-false", "-empty", "-executable", "-readable", "-writable", "-nouser", "-nogroup", "-prune",
              "-quit", "-depth", "-d", "-mount", "-xdev", "-follow", "-noleaf", "-daystart", "-ignore_readdir_race",
              "-noignore_readdir_race", "-warn", "-nowarn", "-print", "-print0", "-ls", "-delete"}
_FIND_ARG1 = {"-maxdepth", "-mindepth", "-regextype", "-files0-from", "-type", "-xtype", "-user", "-group", "-perm",
              "-size", "-mtime", "-atime", "-ctime", "-mmin", "-amin", "-cmin", "-newer", "-anewer", "-cnewer",
              "-samefile", "-inum", "-links", "-uid", "-gid", "-used", "-fstype", "-context", "-lname", "-ilname",
              "-fprint", "-fprint0", "-fls", "-printf", *_FIND_NAME, *_FIND_PATH, *_FIND_REGEX}
_FIND_ACTS = {"-print", "-print0", "-ls", "-delete", "-fprint", "-fprint0", "-fls", "-printf", "-fprintf", "-exec",
              "-execdir", "-ok", "-okdir"}
_FIND_RUNS = {"-exec", "-execdir", "-ok", "-okdir"}


class _FindSyntax(Exception):
    pass


class _FindParse:
    def __init__(self, words: list[str]) -> None:
        self.w, self.k = words, 0

    def peek(self) -> str | None:
        return self.w[self.k] if self.k < len(self.w) else None

    def take(self) -> str:
        if self.k >= len(self.w):
            raise _FindSyntax
        self.k += 1
        return self.w[self.k - 1]

    def comma(self) -> tuple:
        node = self.alt()
        while self.peek() == ",":
            self.take()
            node = (",", node, self.alt())
        return node

    def alt(self) -> tuple:
        node = self.seq()
        while self.peek() in ("-o", "-or"):
            self.take()
            node = ("-o", node, self.seq())
        return node

    def seq(self) -> tuple:
        node = self.unary()
        while self.peek() not in (None, ")", ",", "-o", "-or"):
            if self.peek() in ("-a", "-and"):
                self.take()
            node = ("-a", node, self.unary())
        return node

    def unary(self) -> tuple:
        a = self.take()
        if a == "-daystart":  # GNU find takes it out of the expression: ``! -daystart -name x`` is ``! -name x``
            return self.unary() if self.peek() not in (None, ")", ",", "-o", "-or", "-a", "-and") else ("test", "-true", None)
        if a in ("!", "-not"):
            return ("!", self.unary())
        if a == "(":
            node = self.comma()
            if self.take() != ")":
                raise _FindSyntax
            return node
        return self.primary(a)

    def primary(self, a: str) -> tuple:
        if a in _FIND_RUNS:
            while self.take() not in (";", "+"):
                pass
            return ("act", a)
        if a in _FIND_ARG0:
            return ("act", a) if a in _FIND_ACTS else ("test", a, None)
        if a in _FIND_ARG1 or re.fullmatch(r"-newer[aBcmt][aBcmt]", a):
            arg = self.take()
            return ("act", a) if a in _FIND_ACTS else ("test", a, arg)
        if a == "-fprintf":
            self.take()
            self.take()
            return ("act", a)
        raise _FindSyntax  # a word the guard does not know: the find may print anything


def _find_truth(node: tuple, path: str) -> set[bool]:
    # What a test may answer for the path: a plain -name / -path pattern is read, -true / -false known, the rest may
    # answer either way (-prune only stops the descent and is true).
    test, pat = node[1], node[2]
    if test in ("-true", "-prune"):
        return {True}
    if test == "-false":
        return {False}
    if test in _FIND_NAME | _FIND_PATH and _PLAIN_GLOB.fullmatch(pat):
        subject = path.rpartition("/")[2] if test in _FIND_NAME else path
        return {_find_match(subject, pat, test.startswith("-i"))}
    return {True, False}


def _find_eval(node: tuple, path: str, named: bool, memo: dict) -> tuple[frozenset, bool]:
    # The answers (each with whether a name test said yes on the way) the expression may give for the path, and
    # whether an action may run on it on a named way.
    key = (id(node), named)
    if key in memo:
        return memo[key]
    kind = node[0]
    if kind == "test":
        name_test = node[1] in _FIND_NAME | _FIND_PATH | _FIND_REGEX
        out = (frozenset((r, named or (r and name_test)) for r in _find_truth(node, path)), False)
    elif kind == "act":
        out = (frozenset((r, named) for r in ({True, False} if node[1] in _FIND_RUNS else {True})), named)
    elif kind == "!":
        got, acts = _find_eval(node[1], path, named, memo)
        out = (frozenset((not r, n) for r, n in got), acts)
    else:
        out = _find_pair(node, path, named, memo)
    memo[key] = out
    return out


def _find_pair(node: tuple, path: str, named: bool, memo: dict) -> tuple[frozenset, bool]:
    # ``A -a B`` runs B where A said yes, ``A -o B`` where A said no, ``A , B`` always; GNU find's comma answers
    # what B or (after some tests on the left) what A answers.
    kind, left, right = node
    got, acts = _find_eval(left, path, named, memo)
    out = set(got) if kind == "," else set()
    for r, n in got:
        if kind == "," or r == (kind == "-a"):
            got_b, acts_b = _find_eval(right, path, n, memo)
            out |= got_b
            acts = acts or acts_b
        else:
            out.add((r, n))
    return frozenset(out), acts


def _find_acts(node: tuple) -> bool:
    return node[0] == "act" or (node[0] != "test" and any(_find_acts(x) for x in node[1:] if isinstance(x, tuple)))


def _find_keeps(path: str, expr: list[str], relative: bool) -> bool:
    # The find may name the path: an action may run on it, or, without an action, the expression may answer yes.
    # Below a relative folder only a way through a name test counts (``find . -type f`` is not read as reaching .env).
    if not expr:
        return not relative
    tree = _find_tree(tuple(expr))
    if tree is None:
        return True
    try:
        got, acts = _find_eval(tree, path, not relative, {})
    except RecursionError:  # nested too deep to read: it may print anything
        return True
    return acts or (not _find_acts(tree) and (True, True) in got)


@functools.lru_cache(maxsize=64)
def _find_tree(expr: tuple[str, ...]) -> tuple | None:
    # The parsed expression, None when the guard cannot read it.
    try:
        parse = _FindParse(list(expr))
        tree = parse.comma()
    except (_FindSyntax, RecursionError):
        return None
    return tree if parse.peek() is None else None


def _find_names(rest: list[str]) -> list[str]:
    # What a find names: its start folders, anything in them, and what its -name and -path patterns match there
    # (``find . -name '.env*'`` names ``./.env*``).
    k = 0
    while k < len(rest) and (rest[k] in ("-H", "-L", "-P", "-D") or re.fullmatch(r"-O\d*", rest[k])):
        k += 2 if rest[k] == "-D" else 1
    end = next((j for j in range(k, len(rest)) if rest[j].startswith("-") or rest[j] in ("(", "!")), len(rest))
    starts = rest[k:end] or ["."]
    all_tests = _FIND_NAME | _FIND_PATH | _FIND_REGEX
    kept = [j for j in range(end, len(rest) - 1) if rest[j] in all_tests and not _find_excluded(rest, j)]
    names = [rest[j + 1] for j in kept if rest[j] in _FIND_NAME]
    paths = [rest[j + 1] for j in kept if rest[j] in _FIND_PATH]
    tests = [_find_tests(rest, kept, kinds) for kinds in (_FIND_NAME, _FIND_PATH, _FIND_REGEX)]
    out = []
    for start in starts:
        top = start.rstrip("/") + "/"
        # a -path pattern matches the whole name, which begins with the start folder; its ``*`` also matches ``/``
        under = [p if p.startswith((top, "/")) else top + p.removeprefix("*/") for p in paths]
        under += [top + n for n in names] if names or paths else [top + "*"]
        # the secret files it can reach at any depth whose names and paths its tests let through (``find . -name
        # '*env*'`` reaches ``./.env``, ``find lab -path '*ri-op*'`` lab/ri/ri-operator.key); without a test those of
        # this machine below it
        reach = _secret_reach(start) if any(tests) else _secret_under(start)
        relative = not start.startswith(("~", "/"))
        out += [start, *under, *(f for f in reach if _find_keeps(f, rest[end:], relative))]
    return out


def _find_match(name: str, pattern: str, icase: bool) -> bool:
    # find's -name: a shell pattern on the last name, whose ``*`` matches a leading dot
    return fnmatch.fnmatchcase(name.lower(), pattern.lower()) if icase else fnmatch.fnmatchcase(name, pattern)


def _sub_parallel_mark(text: str, tok: str) -> str:
    return re.sub(r"\{[/\.]*\}", lambda _: tok, text)


def _xargs_mark(words: list[str]) -> str | None:
    # The text xargs replaces with each input word (``-I X``, ``-IX``, ``-i``, ``--replace``), else None.
    for k, a in enumerate(words):
        if a == "-I" and k + 1 < len(words):
            return words[k + 1]
        if a.startswith("-I") and len(a) > 2:
            return a[2:]
        if a in ("-i", "--replace"):
            return "{}"
        if a.startswith(("--replace=", "-i")) and len(a) > 2:
            return a.split("=", 1)[1] if a.startswith("--") else a[2:]
    return None


_READ_OPT_ARG = set("dptnNua")


def _read_vars(node: tuple) -> list[str]:
    # The variables a ``read`` sets (``REPLY`` when it names none), else nothing.
    texts = [w.text for w in node[2]]
    i, _c, _s = _unwrap(texts)
    if i < len(texts) and texts[i] in ("mapfile", "readarray"):
        names = [a for k, a in enumerate(texts[i + 1:]) if not a.startswith("-")
                 and not (k > 0 and re.fullmatch(r"-[dnOsuCc]", texts[i + k]))]
        return names[-1:] or ["MAPFILE"]
    if i >= len(texts) or texts[i] != "read":
        return []
    rest, out, k = texts[i + 1:], [], 0
    while k < len(rest):
        a = rest[k]
        if a.startswith("-") and len(a) > 1:
            if a[-1] == "a" and k + 1 < len(rest):
                out.append(rest[k + 1])
            k += 2 if a[-1] in _READ_OPT_ARG else 1
            continue
        out.append(a)
        k += 1
    return out or ["REPLY"]


def _placed(w: _W, names: list[_W], mark: str) -> list[_W]:
    # A word of an -exec / -x command with the names in place of its mark: ``{}`` becomes every name, and a word that
    # holds it (``sh -c 'cat {}'``) the names joined into it.
    if mark not in w.text:
        return [w]
    if w.text in ("{}", "{/}", "{//}", "{.}", "{/.}"):
        return names
    return [_word(re.sub(r"\{[/.]*\}", " ".join(n.text for n in names), w.text))]


def _joined(words: list[_W], names: list[_W], mark: str) -> int:
    # The words an -exec / -x command's scripts take in (``sh -c 'cat {}; wc {}'``): spent before they are made.
    return len(names) * sum(w.text.count(mark) for w in words if mark in w.text and w.text not in ("{}", "{/}", "{//}", "{.}", "{/.}"))


def _word(text: str) -> _W:
    # A word made from text a command writes (a pipe into xargs, a find's names): a glob in it names files.
    w = _W()
    w.text = text
    w.glob = bool(_GLOB.search(text))
    return w


def _stand_in(w: _W) -> list[str]:
    # The words of the commands inside a word's substitutions: ``rm -rf $(find LEVI/.state -name x)`` removes what
    # the find names.
    if w.stand is None:
        w.stand = [t for sub in w.subs for s in _simples(sub) for t in _operands(s)]
    return w.stand


def _operands(node: tuple) -> list[str]:
    words = [x.text for x in node[2][1:]]
    verb = Path(node[2][0].text).name if node[2] else ""
    return _lister_names(verb, words) if verb in LISTERS else [t for t in words if not t.startswith("-")]


def _sub_spans(text: str) -> list[tuple[int, int]]:
    # Where the ``$( )`` and backtick substitutions of a word's text are, outermost only; none when the word is one.
    spans, k = [], 0
    while k < len(text):
        if text.startswith("$(", k):
            depth, j = 1, k + 2
            while j < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[j], 0)
                j += 1
            spans.append((k, j))
            k = j
        elif text[k] == "`":
            j = text.find("`", k + 1)
            j = len(text) if j < 0 else j + 1
            spans.append((k, j))
            k = j
        else:
            k += 1
    return [] if spans == [(0, len(text))] else spans


def _put_in(text: str, spans: list[tuple[int, int]], names: tuple[str, ...]) -> str:
    out, last = "", 0
    for (a, b), name in zip(spans, names, strict=True):
        out, last = out + text[last:a] + name, b
    return out + text[last:]


def _fed(redirs: list, words: list[_W]) -> list[str]:
    # What a command reads from ``< <(find ...)``, ``<<< "$(ls)"`` and ``xargs -a <(find ...)``: the names written.
    out = [t for r in redirs if r.op in ("<", "<<<") for t in _named(r.target)]
    texts = [w.text for w in words]
    i, _c, _s = _unwrap(texts)
    if "xargs" in (Path(t).name for t in texts[:i]):
        out += [t for w in words[:i] for t in _named(w)]
    return out


def _named(w: _W) -> list[str]:
    # The names the listing commands, echo and printf in a word's substitutions write: ``cat $(find . -name '.env*')``
    # reads what the find names.
    out = []
    for sub in w.subs:
        out += _listed(sub)
        out += [t for text in _produced(sub) for t in text.split()]
    return out


GREPS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack"})
_GREP_VALUE_OPTS = frozenset({"-A", "-B", "-C", "-m", "-g", "-t", "-T", "-d", "-D", "--include", "--exclude",
                              "--exclude-dir", "--max-count", "--glob", "--type", "--type-not", "--color"})


def _grep_file_arg(text: str) -> str | None:
    if text.startswith("--file="):
        return text.split("=", 1)[1] or None
    m = re.fullmatch(r"-[0-9a-df-zA-Z]*f(.+)", text, re.DOTALL)
    if m and not text.startswith("--"):
        return m.group(1)
    return None


def _grep_patterns(args: list[_W]) -> set[int]:
    # Indexes of the words that are search patterns, not files: the values of ``-e``, else the first operand when
    # another follows (``grep .`` alone may be a directory given to a recursive search).
    pats, pos, k, from_file = set(), [], 0, False
    while k < len(args):
        a = args[k].text
        cluster = re.fullmatch(r"-[a-zA-Z]+", a)
        if (a in ("-e", "--regexp") or (cluster and a[-1] == "e")) and k + 1 < len(args):
            pats.add(k + 1)
            k += 1
        elif a in ("-f", "--file") or (cluster and a[-1] == "f"):  # the value is a file to read: a path
            from_file = True
            k += 1
        elif _grep_file_arg(a) is not None:
            from_file = True
        elif a in _GREP_VALUE_OPTS:
            k += 1
        elif not a.startswith("-"):
            pos.append(k)
        k += 1
    return pats or ({pos[0]} if len(pos) > 1 and not from_file else set())


def _sed_long(args: list[_W], i: int, scripts: set[int]) -> tuple[int, bool, bool]:
    # A ``--long`` sed option at ``i``: the index of its last word, whether it edits in place, whether it gives a script.
    a = args[i].text
    name = a.split("=", 1)[0]
    in_place, have_e = name == "--in-place", False
    if name == "--expression":
        if "=" in a:
            scripts.add(i)
        elif i + 1 < len(args):
            scripts.add(i + 1)
            i += 1
        have_e = True
    elif name in ("--file", "--line-length") and "=" not in a:
        i += 1
        have_e = name == "--file"
    elif name == "--file":
        have_e = True
    return i, in_place, have_e


def _sed_short(args: list[_W], i: int, scripts: set[int]) -> tuple[int, bool, bool]:
    # A ``-abc`` sed option cluster at ``i``: the same three values as ``_sed_long``.
    a = args[i].text
    for j, ch in enumerate(a[1:], 1):
        if ch == "i":
            return i, True, False
        if ch == "e":
            if a[j + 1:]:
                scripts.add(i)
            elif i + 1 < len(args):
                scripts.add(i + 1)
                i += 1
            return i, False, True
        if ch in "fl":
            return (i if a[j + 1:] else i + 1), False, ch == "f"
    return i, False, False


def _sed_args(args: list[_W]) -> tuple[set[int], bool]:
    # Indexes of the sed script words, and whether it edits in place.
    scripts, in_place, i, have_e = set(), False, 0, False
    first_plain = None
    while i < len(args):
        a = args[i].text
        ip = he = False
        if a.startswith("--"):
            i, ip, he = _sed_long(args, i, scripts)
        elif a.startswith("-") and len(a) > 1:
            i, ip, he = _sed_short(args, i, scripts)
        elif first_plain is None:
            first_plain = i
        in_place, have_e = in_place or ip, have_e or he
        i += 1
    if not have_e and first_plain is not None:
        scripts.add(first_plain)
    return scripts, in_place


class _Sed:
    # A reader of a sed script that collects the files it names and the commands of its ``e`` forms.
    __slots__ = ("execs", "files", "i", "n", "s")

    def __init__(self, script: str) -> None:
        self.s, self.n, self.i = script, len(script), 0
        self.files: list[tuple[str, bool]] = []
        self.execs: list[str] = []

    def delimited(self, pos: int, d: str) -> int:
        while pos < self.n and self.s[pos] != d:
            pos += 2 if self.s[pos] == "\\" else 1
        return pos

    def eol(self, pos: int) -> int:
        j = self.s.find("\n", pos)
        return self.n if j < 0 else j

    def regex(self) -> None:
        s = self.s
        d = s[self.i + 1] if s[self.i] == "\\" and self.i + 1 < self.n else "/"
        self.i = self.delimited(self.i + (2 if s[self.i] == "\\" else 1), d) + 1

    def address(self) -> None:
        s, n = self.s, self.n
        while self.i < n and s[self.i] in " \t0123456789$,~+!":
            self.i += 1
        if self.i < n and s[self.i] in "/\\":  # a regex address
            self.regex()
            while self.i < n and s[self.i] in "IM,!0123456789$~+ \t":
                self.i += 1
                if s[self.i - 1] == "," and self.i < n and s[self.i] in "/\\":
                    self.regex()

    def substitute(self, c: str) -> bool:
        s, n = self.s, self.n
        if self.i >= n:
            return False
        d = s[self.i]
        self.i = self.delimited(self.delimited(self.i + 1, d) + 1, d) + 1
        while c == "s" and self.i < n and s[self.i] not in ";\n}#":
            if s[self.i] == "e":
                return False
            if s[self.i] == "w":
                j = self.eol(self.i)
                self.files.append((s[self.i + 1:j].strip(), True))
                self.i = j
                break
            self.i += 1
        return True

    def file_command(self, c: str) -> None:
        j = self.eol(self.i)
        if c == "e":
            self.execs.append(self.s[self.i:j].strip())
        else:
            self.files.append((self.s[self.i:j].strip(), c in "wW"))
        self.i = j

    def command(self, c: str) -> bool:
        s, n = self.s, self.n
        if c in "sy":
            return self.substitute(c)
        if c in "wWrRe":
            self.file_command(c)
        elif c in "aic":
            while self.i < n and s[self.i] != "\n":
                self.i += 2 if s[self.i] == "\\" else 1
        elif c in ":btT":
            while self.i < n and s[self.i] not in ";\n}":
                self.i += 1
        elif c in "qQlL":
            while self.i < n and s[self.i] in " \t0123456789":
                self.i += 1
        elif c == "#":
            self.i = self.eol(self.i)
        else:
            return c in "=dDgGhHnNpPxzF"
        return True

    def read(self) -> tuple[list[tuple[str, bool]], list[str]] | None:
        while self.i < self.n:
            if self.s[self.i] in " \t\n;{}":
                self.i += 1
                continue
            self.address()
            if self.i >= self.n:
                break
            c = self.s[self.i]
            self.i += 1
            if not self.command(c):
                return None
        return self.files, self.execs


def _sed_script(script: str) -> tuple[list[tuple[str, bool]], list[str]] | None:
    # The files a sed script names (``w FILE``, ``r FILE``, ``s///w FILE``; True when written) and the commands of its
    # ``e`` forms; None when the script is not read.
    return _Sed(script).read()


class _E:
    # One command's evaluation. A state is ``(cwds, stack)``: every directory the command may be running in, and the
    # ``pushd`` stack. A relative path is read from the directory the command runs in and from nowhere else. After a
    # ``cd`` the shell may not have moved (the target may not exist), so a ``cd`` adds its target to the set, the old
    # directory staying in it with a leading ``?`` (suspected: it counts for the protected roots, not for ``..`` out of
    # the workspace); the command after ``cd X &&`` runs in X only, but what follows the list (``; B``) runs where
    # the shell is after a failed ``cd`` too, except after ``cd X || exit``; after ``a || b`` a ``&&`` runs in what
    # either side left.
    # A ``cd`` the guard cannot follow (``cd -``, ``cd $VAR``, a ``cd`` in a loop, ``popd``) or that a pipe stage may
    # have run elsewhere leaves the state UNKNOWN: every directory reached so far, the workspace and LEVI, all
    # suspected. A path spelled from the workspace (``LEVI/.state/x``, ``data_robot/x``) is also read from it. A subshell, ``$( )`` and a child shell keep their ``cd`` to themselves. The command runs
    # twice: the second pass also reads redirect targets and the strings a shell gets from every directory the first one
    # reached (a loop, a function or a later ``cd`` can run them there).

    def __init__(self, env: dict[str, str]) -> None:
        self.env = env
        self.values: dict[str, set[str]] = {}  # what this command assigns each shell variable, wherever
        self.pwd = env.get("PWD", os.getcwd())
        self.blind = env.get("LEVI_BLIND_ACCESS") == "1"
        self.reach = {self.pwd}
        self.funcs: dict[str, tuple] = {}
        self.live: set[str] = set()
        self.units = BUDGET
        self.cds = 0
        self.depth = 0
        self.soft = 0  # >0 while reading text that is data: only what a command would do counts, not what a word says
        self.late: frozenset = frozenset()
        self.done: set[tuple] = set()
        self.written: dict[str, list[str]] = {}
        self.written_evicted: set[str] = set()
        self.fed_reads: set[int] = set()
        self.overflow: set[str] = set()
        self.okst: tuple | None = None
        self.exact: tuple | None = None  # the state after a ``cd X`` (X only), read by ``cd X || exit``
        self.exact_new: tuple | None = None

    def run(self, cmd: str) -> None:
        # Two passes: the second also reads redirect targets and the strings given to a shell from every directory the
        #         first one reached, since a loop, a function or a later ``cd`` can run them there.
        tree = _parse(cmd)
        start = (frozenset([self.pwd]), ())
        self.ev(tree, start)
        self.late = frozenset("?" + d for d in self.reach if d != self.pwd)  # where a later cd takes the command
        self.funcs, self.live, self.units, self.done, self.written = {}, set(), BUDGET, set(), {}
        self.written_evicted, self.fed_reads = set(), set()
        self.ev(tree, start)

    # -- limits and states ---------------------------------------------------------------------------------------
    def spend(self, n: int) -> None:
        self.units -= n
        if self.units < 0:
            raise _Refused(_refuse("complex", "this command is too long or branches too much to check in every "
                                   "directory a cd may leave it in: split it, put the script in a file, or write "
                                   "absolute paths"))

    def widen(self, dirs: frozenset) -> None:
        self.reach |= dirs
        if len(self.reach) > MAX_DIRS:
            self.spend(BUDGET + 1)

    def unknown(self) -> tuple:
        return frozenset("?" + d.removeprefix("?") for d in self.reach | {str(WORKSPACE), str(PRODUCT)}), ()

    @staticmethod
    def join(a: tuple, b: tuple) -> tuple:
        return a[0] | b[0], a[1] if a[1] == b[1] else ()

    def local(self, node: tuple, st: tuple) -> tuple:
        # Run ``node`` in a subshell, a substitution or a child shell: its ``cd`` does not reach the caller.
        n0 = self.cds
        self.ev(node, st)
        self.cds = n0
        return st

    def code(self, text: str, st: tuple) -> tuple:
        # Run text a shell reads (``bash -c``, a piped script, a heredoc given to a shell) in a copy of the state.
        st = (st[0] | self.late, st[1])
        key = (text, st, self.soft)
        if key in self.done:  # the same text from the same place was read and passed already
            return st
        self.done.add(key)
        self.depth += 1
        if self.depth > 16:
            self.spend(BUDGET + 1)
        try:
            tree = _parse(text)
        except _Unparsed:
            self.done.discard(key)
            raise
        finally:
            self.depth -= 1
        self.depth += 1
        try:
            return self.local(tree, st)
        finally:
            self.depth -= 1

    def soft_text(self, text: str, st: tuple) -> None:
        # Text that is data (an echo, a heredoc given to cat) is still a script if it reads like one: each command in
        #         it is checked for what it does (push, kill, a write into a read-only place), not for the words it names.
        self.soft += 1
        try:
            for part in (text, *text.split("\n")):  # the whole text, then each line of it by itself
                try:
                    self.code(part, st)
                except _Unparsed:
                    pass
        finally:
            self.soft -= 1

    def feed(self, text: str, st: tuple) -> None:
        # Script text that a pipe, a here-document or a here-string gives to a shell: read as shell, and, since a
        #         quoted or escaped operator word becomes an operator once the shell reads it, every run of up to twelve words
        #         is also taken for a command and every ``>`` for a redirection.
        self.code(text, st)
        plain = re.sub(r"[\\'\"]", "", text)
        cwds = st[0] | self.late
        for m in re.finditer(r"(?:>>?|&>>?|>\|)\s*([^\s;&|()<>]+)", plain):
            if self.protected(m.group(1), cwds, True):
                raise _Refused(_refuse("read-only", RO_WHY))
        words = [w for w in re.split(r"[\s;&|()<>]+", plain) if w]
        self.soft += 1
        n0 = self.cds
        try:
            for k in range(len(words)):
                seg = words[k:k + 12]
                hit = _verb_hit(seg)
                if hit:
                    raise _Refused(hit)
                args = [_word(t) for t in seg[1:]]
                self.paths_of(Path(seg[0]).name, args, seg[1:], set(), [], (cwds, ()))
        finally:
            self.soft -= 1
            self.cds = n0

    # -- hits ----------------------------------------------------------------------------------------------------
    def text_hit(self, text: str) -> None:
        if self.soft:
            return
        hit = _check_text(_TILDE.sub(str(HOME), text) if "~" in text else text, self.env)
        if hit:
            raise _Refused(hit)

    def dirs_for(self, tok: str, cwds: frozenset, spelled: bool) -> frozenset:
        # The directories a relative path is read from: where the command runs, and the workspace for a path spelled
        # from it (``LEVI/.state/x``, ``data_robot/x``), which is the one spelling an agent copies from a manual.
        return cwds | ({str(WORKSPACE)} if spelled and _WS_SPELLED.match(tok) else frozenset())

    def protected(self, word: str, cwds: frozenset, spelled: bool) -> bool:
        if not word or word.startswith("-"):
            return False
        for tok in self.spellings(word):
            for c in self.dirs_for(tok, cwds, spelled):
                self.spend(1)
                a = _abs_at(tok, c)
                if READ_ONLY.search(a) or (_GLOB.search(tok) and _glob_hit(a)):
                    return True
        return False

    def spellings(self, word: str) -> list[str]:
        # Every token a word may be read as: its expansions (``$PWD``, ``${X:-d}``, assigned values), brace forms and
        # the pieces of an option with a value.
        return [t for spelled in _expansions(word, self.values) for t in _tokens(spelled)]

    def assign(self, name: str, texts: list[str]) -> None:
        # What a variable may hold: every value this command gives it, itself expanded (``B=$A``), at most 16.
        # Record overflow or unresolved dynamic values so chdir never treats the variable as fully known.
        held = self.values.setdefault(name, set())
        for text in texts:
            exps = _expansions(text, self.values)
            if re.search(r"[$`]", text) and (
                _has_unknown_var(text, self.values, self.overflow)
                or len(exps) == 1
                or any(re.search(r"[$`]", e) for e in exps[1:])
            ):
                self.overflow.add(name)
            for spelled in exps:
                if spelled in held:
                    continue
                if len(held) < 16:
                    held.add(spelled)
                else:
                    self.overflow.add(name)

    def path_hit(self, word: str, cwds: frozenset, write: bool) -> None:
        # ``word`` read as a path from every directory the command may run in.
        if self.soft and not write:
            return
        for tok in self.spellings(word):
            for c in self.dirs_for(tok, cwds, True):
                self.spend(1)
                a = _abs_at(tok, c)
                if write and (READ_ONLY.search(a) or (_GLOB.search(tok) and _glob_hit(a))):
                    why = ("read-only", RO_WHY)
                elif SECRET.search(a):
                    why = ("secrets", SECRET_WHY)
                elif not self.blind and BLIND.search(a):
                    why = ("blind", BLIND_WHY)
                elif OTHERS.search(a) and not c.startswith("?"):  # a suspected directory is not worth a ``..`` away
                    why = ("others", OTHERS_WHY)
                else:
                    continue
                note = f" (read from {c.removeprefix('?')}, where a cd in this command may leave it)" if c != self.pwd else ""
                raise _Refused(_refuse(why[0], why[1] + note))

    def secret_glob(self, word: str, cwds: frozenset) -> None:
        for tok in self.spellings(word):
            for c in self.dirs_for(tok, cwds, True):
                self.spend(1)
                if _secret_glob(_abs_at(tok, c)):
                    raise _Refused(_refuse("secrets", SECRET_WHY))

    def scan(self, ws: list[_W], data: set[int], cwds: frozenset) -> None:
        if self.soft:
            return
        for k, w in enumerate(ws):
            if k in data:
                continue
            self.text_hit(w.text)
            if not (w.text.startswith("-") and "=" not in w.text):
                self.path_hit(w.text, cwds, False)
                self.secret_names(w, cwds)

    def secret_names(self, w: _W, cwds: frozenset) -> None:
        # The globs a word may stand for that can name a secret file: an unquoted glob (a quoted `-k "a/.*"` is a
        # pattern), a listed name a variable holds (``for f in $(ls ~/.codex/*); do cat "$f"``), what a listing in a
        # substitution writes (``cat $(find . -name '.env*')``).
        if w.glob:
            self.secret_glob(w.text, cwds)
        elif w.dyn:  # the values the variables hold, not a script or a substitution's text (``H=$(grep ...)``)
            for spelled in _expansions(w.text, self.values)[1:]:
                if not (_prose(spelled) or "$(" in spelled or "`" in spelled):
                    self.secret_glob(spelled, cwds)
        named = _named(w)
        spans = _sub_spans(w.text)
        options = [*dict.fromkeys(named), "*"]
        self.spend(min(len(options) ** len(spans), BUDGET + 1) if spans else 0)
        # ``cat ~/.codex/$(ls ~/.codex)`` reads ~/.codex/auth.json: the names in place of the substitutions
        placed = [_put_in(w.text, spans, combo) for combo in itertools.product(options, repeat=len(spans))] if spans else []
        for t in {*named, *placed}:
            self.path_hit(t, cwds, False)
            if _GLOB.search(t):
                self.secret_glob(t, cwds)

    # -- the tree ------------------------------------------------------------------------------------------------
    def ev(self, node: tuple, st: tuple) -> tuple:
        self.spend(1)
        self.okst = self.exact = None
        out = getattr(self, "ev_" + node[0])(node, st)
        if node[0] != "simple":
            self.okst = self.exact = None
        return out

    def sub(self, node: tuple, st: tuple) -> None:
        self.ev(node, st)

    def redirs_of(self, redirs: list[_R], st: tuple) -> None:
        for r in redirs:
            for s in (*r.subs, *r.target.subs):
                self.sub(s, st)
            self.redir_path(r, st[0])

    def redir_path(self, r: _R, cwds: frozenset) -> None:
        text = r.target.text
        if self.soft or r.op in ("<<", "<<-", "<<<") or (r.op in (">&", "<&") and re.fullmatch(r"\d+-?|-", text)):
            return
        self.text_hit(text)
        self.path_hit(text, cwds | self.late, r.op not in ("<", "<&"))

    def ev_list(self, node: tuple, st: tuple) -> tuple:
        for child, bg in node[1]:
            st = self.local(child, st) if bg else self.ev(child, st)
        return st

    def ev_andor(self, node: tuple, st: tuple) -> tuple:
        cur = self.ev(node[1], st)
        succ, fail = self.okst or cur, cur  # where the list so far may stand with status 0, and with another status
        stays = self.exact if len(node[2]) == 1 and node[2][0][0] == "||" and _exits(node[2][0][1]) else None
        for op, child in node[2]:
            cur = self.ev(child, succ if op == "&&" else fail)
            ok = self.okst or cur
            succ, fail = (ok, self.join(fail, cur)) if op == "&&" else (self.join(succ, ok), cur)
        self.okst = self.exact = None
        return stays or self.join(succ, fail)  # ``cd X || exit``: the shell is in X or gone

    def ev_pipe(self, node: tuple, st: tuple) -> tuple:
        stages = node[1]
        last_shell = max((k for k, s in enumerate(stages) if any(_stdin_shell(x) for x in _simples(s))), default=-1)
        for k in range(last_shell):
            for text in _produced(stages[k]):
                self.feed(text, st)
        made: list[str] = []  # what the stages before this one write into the pipe
        for stage in stages:
            for s in _simples(stage):
                verb, argv = _stdin_interp(s)
                for text in made if verb else ():
                    self.interp_text(verb, text, argv, (st[0] | self.late, st[1]))
                self.xargs(s, made, st)
            self.read_into(stage, made)
            self.remember_pipe_tee(stage, made, st[0])
            made += [*_produced(stage), *self.written_cat(stage, st[0]), *_listed(stage)]
        n0, start = self.cds, st
        for s in stages[:-1]:
            self.ev(s, start)
            if self.cds != n0:  # a stage that moved: the guard does not know where the next one runs
                start = self.unknown()
        out = self.ev(stages[-1], start)
        return self.join(out, self.unknown()) if self.cds != n0 else out

    def _xargs_many(self, head: list[_W], tail: list[_W], mark: str | None, words: list[str], st: tuple,
                    unsafe_ctx: bool) -> None:
        verb = Path(tail[0].text).name if tail else ""
        unsafe = (
            unsafe_ctx
            or not tail
            or tail[0].dyn
            or tail[0].glob
            or mark is not None
            or len(words) > 512
            or verb in SHELLS
            or verb in WALKERS
            or verb in _XARGS_UNSAFE
            or bool(INTERP.fullmatch(verb))
        )
        if unsafe:
            self.spend(BUDGET + 1)
        self.local(("simple", [], head + tail + [_word(words[0])], []), st)
        write = verb in WRITE_VERBS
        for tok in words:
            self.spend(max(1, len(tok) // 16))
            self.text_hit(tok)
            self.path_hit(tok, st[0], write)
            if _GLOB.search(tok):
                self.secret_glob(tok, st[0])

    def _run_xargs_mark(self, head: list[_W], tail: list[_W], mark: str, words: list[str], is_parallel: bool,
                        st: tuple, code_st: tuple) -> None:
        p_shell = is_parallel and _parallel_shell(tail)
        tmpl = " ".join(w.text for w in tail) if p_shell else ""
        has_tmpl_mark = bool(p_shell and (mark in tmpl or re.search(r"\{[/\.]*\}", tmpl)))
        for tok in words:
            if p_shell:
                cmd_str = _sub_parallel_mark(tmpl, tok) if has_tmpl_mark else f"{tmpl} {tok}"
                self.spend(max(1, len(cmd_str) // 4))
                self.code(cmd_str, code_st)
                if len(tail) == 1:
                    continue
            replaced = [
                _word(_sub_parallel_mark(w.text, tok) if is_parallel else w.text.replace(mark, tok))
                if (mark in w.text or (is_parallel and re.search(r"\{[/\.]*\}", w.text)))
                else w
                for w in tail
            ]
            cmd = head + replaced
            self.spend(max(len(cmd), sum(len(w.text) for w in replaced) // 4))
            self.local(("simple", [], cmd, []), st)

    def _xargs_code_st(self, words: list[_W], chdir: tuple[int, str | None] | None, st: tuple) -> tuple:
        if chdir is None:
            return st
        dirs = self.target_dirs(words[chdir[0]] if chdir[1] is None else None, chdir[1], st[0])
        return (dirs if dirs is not None else self.unknown()[0], st[1])

    def xargs(self, node: tuple, made: list[str], st: tuple) -> None:
        # ``echo DIR | xargs rm -rf`` / ``parallel``: run the target with the words the pipe writes as its arguments.
        texts = [w.text for w in node[2]]
        i, chdir, split = _unwrap(texts)
        wrapper_names = {Path(t).name for t in texts[:i]}
        if not (wrapper_names & {"xargs", "parallel"}):
            return
        for w in node[2][:i]:  # ``xargs -a ~/.codex/$(ls ~/.codex)`` reads the file it names
            if w.subs:
                self.secret_names(w, st[0])
        if not made:
            return
        words = [t for text in made for t in re.split(r"[\s\x00]+", text) if t]
        if not words:
            return
        is_parallel = "parallel" in wrapper_names
        tail = node[2][i:]
        has_p_mark = is_parallel and any(re.search(r"\{[/\.]*\}", w.text) for w in tail)
        mark = _xargs_mark(texts[:i]) or ("{}" if has_p_mark else None)
        head = [_word(w.text) if w.subs else w for w in node[2][:i]]
        p_shell = is_parallel and _parallel_shell(tail)
        if len(words) > 64:
            self._xargs_many(head, tail, mark, words, st, bool(chdir or split or p_shell))
            return
        if mark is None and not p_shell:
            cmd = head + tail + [_word(tok) for tok in words]
            self.spend(max(len(cmd), sum(len(w.text) for w in cmd) // 4))
            self.local(("simple", [], cmd, []), st)
            return
        code_st = self._xargs_code_st(node[2], chdir, st) if p_shell else st
        self._run_xargs_mark(head, tail, mark or "{}", words, is_parallel, st, code_st)

    def read_into(self, node: tuple, made: list[str]) -> None:
        # ``find DIR | while read f; do rm "$f"; done``: what a ``read`` in ``node`` sets is any word it is fed.
        words = [t for text in made for t in re.split(r"[\s\x00]+", text) if t]
        for s in _simples(node):
            names = _read_vars(s)
            if not names or not words or _has_file_stdin(s[3]):
                continue
            self.fed_reads.add(id(s))
            for name in names:
                self.assign(name, words)

    def ev_sub(self, node: tuple, st: tuple) -> tuple:
        out = self.local(node[1], st)
        self.redirs_of(node[2], st)
        return out

    def ev_group(self, node: tuple, st: tuple) -> tuple:
        out = self.ev(node[1], st)
        self.redirs_of(node[2], out)
        return out

    def ev_if(self, node: tuple, st: tuple) -> tuple:
        cur, outs = st, []
        for cond, body in node[1]:
            cur = self.ev(cond, cur)
            outs.append(self.ev(body, cur))
        outs.append(self.ev(node[2], cur) if node[2] else cur)
        out = outs[0]
        for o in outs[1:]:
            out = self.join(out, o)
        self.redirs_of(node[3], out)
        return out

    def ev_loop(self, node: tuple, st: tuple) -> tuple:
        head, body = node[1], node[2]
        n0 = self.cds
        if isinstance(head, tuple):
            if _has_file_stdin(node[3]):
                for s in _simples(head):
                    self.overflow.update(_read_vars(s))
            else:
                self.read_into(head, _fed(node[3], []))  # ``while read f; do ...; done < <(find DIR)``
            cur = self.ev(head, st)
        else:
            for w in head:
                for s in w.subs:
                    self.sub(s, st)
            self.scan(head, set(), st[0])
            if node[4]:  # ``for f in $(find DIR)``: f may be DIR or anything in it
                self.assign(node[4], [t for w in head for t in (w.text, *_stand_in(w))])
            cur = st
        after = self.ev(body, cur)
        if self.cds != n0:  # a cd in a loop moves again on the next round
            u = self.unknown()
            if isinstance(head, tuple):
                self.ev(head, u)
            self.ev(body, u)
            after = cur = u
        out = self.join(cur, after)
        self.redirs_of(node[3], out)
        return out

    def ev_case(self, node: tuple, st: tuple) -> tuple:
        for s in node[1].subs:
            self.sub(s, st)
        self.scan([node[1]], set(), st[0])
        out = st
        for _pats, body in node[2]:
            out = self.join(out, self.ev(body, st))
        self.redirs_of(node[3], out)
        return out

    def ev_func(self, node: tuple, st: tuple) -> tuple:
        self.funcs[node[1]] = node[2]
        self.local(node[2], st)  # the body runs at the call; its words are read here once
        return st

    # -- simple commands -----------------------------------------------------------------------------------------
    def ev_simple(self, node: tuple, st: tuple) -> tuple:
        for _name, v in node[1]:
            for s in v.subs:
                self.sub(s, st)
        for w in node[2]:
            for s in w.subs:
                self.sub(s, st)
        for r in node[3]:
            for s in (*r.subs, *r.target.subs):
                self.sub(s, st)
        self.read_into(node, _fed(node[3], node[2]))  # ``mapfile -t a < <(find DIR)``, ``read f < <(ls)``
        self.exact_new = None
        out, ok = self.simple(node, st)
        self.okst, self.exact, self.exact_new = ok, self.exact_new, None
        return out

    def target_dirs(self, w: _W | None, tail: str | None, cwds: frozenset) -> frozenset | None:
        # Where ``cd TARGET`` goes from every directory in ``cwds``; None when the target is not known.
        t = tail if tail is not None else (w.text if w else str(HOME))
        # ``cd $PWD/x``, ``cd $D``: the spellings the variables give, when every expansion in them is known
        exps = _expansions(t, self.values)[1:]
        known = [e for e in exps if not re.search(r"[$`]", e)]
        if w is not None and w.dyn and not w.glob and known and not _has_unknown_var(t, self.values, self.overflow) and len(known) == len(exps):
            self.spend(len(cwds) * len(known))
            new = frozenset(_abs_at(e, c) for e in known for c in cwds)
            if len(self.reach | new) > MAX_DIRS:  # a loop over many directories: read as an unknown directory
                return None
            self.widen(new)
            return new
        if (w is not None and (w.dyn or w.glob)) or _STACKARG.fullmatch(t) or t == "-" or t.startswith("~"):
            return None
        self.spend(len(cwds))
        new = frozenset(_abs_at(t, c) for c in cwds)
        self.widen(new)
        return new

    def _bind_assigns(self, assigns: list[tuple[str, _W]]) -> None:
        for name, v in assigns:  # the word is ``NAME=VALUE``; ``F=$(find DIR)`` holds what the find names
            raw_val = _ASSIGN.sub("", v.text, count=1)
            vals = _array_vals(raw_val) if raw_val.startswith("(") and raw_val.endswith(")") else [raw_val]
            self.assign(name, [*vals, *_named(v)])
            if not _prose(v.text):
                self.text_hit(v.text)

    def simple(self, node: tuple, st: tuple) -> tuple[tuple, tuple | None]:
        # The state after the command, and the one a ``&&`` successor starts from when that differs (a ``cd``).
        _, assigns, words, redirs = node
        cwds = st[0]
        self._bind_assigns(assigns)
        for r in redirs:
            self.redir_path(r, cwds)
        if not words:
            return st, None
        inline_stdin = [r.body or "" if r.op != "<<<" else r.target.text for r in redirs
                        if r.op in ("<<", "<<-", "<<<")]
        self.xargs(node, [*inline_stdin, *_fed(redirs, words)], st)
        if inline_stdin:
            self.read_into(node, inline_stdin)
        read_vars = _read_vars(node)
        if read_vars and (_has_file_stdin(redirs) or id(node) not in self.fed_reads):
            self.overflow.update(read_vars)
        texts = [w.text for w in words]
        i, chdir, split = _unwrap(texts)
        for s in split:
            self.code(s, st)
        for w in words[:i]:
            if not (_ASSIGN.match(w.text) and _prose(w.text)):
                self.text_hit(w.text)
        if i >= len(words):
            return st, None
        run = cwds
        if chdir is not None:
            dirs = self.target_dirs(words[chdir[0]] if chdir[1] is None else None, chdir[1], cwds)
            run = dirs if dirs is not None else self.unknown()[0]
        return self.command(words[i:], redirs, st, (run, st[1]))

    def data_words(self, verb: str, args: list[_W]) -> set[int]:
        # Indexes of the arguments that are data (prose, a sed script), not paths to check.
        n, data = len(args), set()
        if verb in ("echo", "printf"):
            return set(range(n))
        for k, w in enumerate(args):
            t = w.text
            opt, _eq, val = t.partition("=")
            if t in FREE_TEXT and k + 1 < n and _prose(args[k + 1].text):
                data.add(k + 1)
            elif opt in FREE_TEXT and val and opt.startswith("--") and _prose(val):
                data.add(k)
            elif verb == "git" and re.fullmatch(r"-[a-zA-Z]*m", t) and k + 1 < n and _prose(args[k + 1].text):
                data.add(k + 1)
            elif verb == "git" and t.startswith("-m") and len(t) > 2 and _prose(t):
                data.add(k)
        if verb == "sed":
            data |= _sed_args(args)[0]
        if verb in GREPS:
            data |= _grep_patterns(args)
        return data

    def chdir(self, verb: str, args: list[_W], st: tuple) -> tuple[tuple, tuple | None]:
        cwds, stack = st
        pos, done = [], False
        for a in args:
            if not done and a.text == "--":
                done = True
            elif done or not re.fullmatch(r"-[LPe@qns]+", a.text):
                pos.append(a)
        self.cds += 1
        self.scan(pos, set(), cwds)
        first = pos[0] if pos else None
        if verb == "popd" or (verb == "pushd" and first is None) or (first is not None and _STACKARG.fullmatch(first.text)):
            if stack and not pos:
                new = stack[0]
                self.widen(new)
                if verb == "popd":  # the stack may not be what the guard followed: every directory reached so far
                    return (new | frozenset("?" + d for d in self.reach), stack[1:]), None
                return (new, (cwds, *stack[1:])), None
            return self.unknown(), None
        new = self.target_dirs(first, None, cwds)
        if new is None:
            return self.unknown(), None
        sure = len(pos) <= 1 and self._target_sure(first)
        pushed = (cwds, *stack) if verb == "pushd" else stack
        if sure:
            self.exact_new = (new, pushed)  # the list ends where this cd went
        stale = frozenset("?" + c.removeprefix("?") for c in cwds)  # where a failed cd leaves it
        return (new | stale, pushed), ((new, pushed) if sure else None)

    def _target_sure(self, first: _W | None) -> bool:
        if first is None:
            return True
        if first.glob or first.subs or first.proc:
            return False
        if not first.dyn:
            return True
        if _has_unknown_var(first.text, self.values, self.overflow):
            return False
        exps = _expansions(first.text, self.values)[1:]
        return bool(exps) and all(not re.search(r"[$`*?[\]]", e) for e in exps)

    def bind(self, verb: str, atext: list[str]) -> None:
        # The values a function call gives ``$1``... and ``$@``, ``set -- ...``, and ``export A=...`` and its kin.
        if verb in self.funcs:
            for k, a in enumerate(atext[:9], 1):
                self.assign(str(k), [a])
            self.assign("@", atext)
        elif verb == "set":
            vals = atext[atext.index("--") + 1:] if "--" in atext else [a for a in atext if not a.startswith(("-", "+"))]
            for k, a in enumerate(vals[:9], 1):
                self.assign(str(k), [a])
            if vals:
                self.assign("@", vals)
                self.assign("*", [" ".join(vals)])
        elif verb in ("export", "declare", "local", "readonly", "typeset"):
            for a in atext:
                m = re.fullmatch(r"([A-Za-z_]\w*)(?:\[[^\]]*\])?\+?=(.*)", a, re.DOTALL)
                if m:
                    raw = m.group(2)
                    vals = _array_vals(raw) if raw.startswith("(") and raw.endswith(")") else [raw]
                    self.assign(m.group(1), vals)
            self.overflow.update(_decl_bare_vars(verb, atext))
        elif verb == "unset":
            self.overflow.update(_unset_vars(atext, self.values, self.overflow))

    def call(self, name: str, st: tuple) -> tuple:
        if name in self.live:
            return st
        self.live.add(name)
        try:
            return self.ev(self.funcs[name], st)
        finally:
            self.live.discard(name)

    def command(self, cw: list[_W], redirs: list[_R], st: tuple, run_st: tuple) -> tuple[tuple, tuple | None]:
        run = run_st[0]
        verb_w, args = cw[0], cw[1:]
        verb = "." if verb_w.text == "." else Path(verb_w.text).name
        atext = [a.text for a in args]
        if verb_w.dyn or (verb_w.glob and verb_w.text not in ("[", "[[")):  # a command word from an expansion: no verb rule applies, so read every word
            return self.dynamic_verb(cw, args, st, run)
        hit = _verb_hit([verb_w.text, *atext])
        if hit:
            raise _Refused(hit)
        if _is_deploy_push([verb_w.text, *atext]):
            return st, None
        self.scan([verb_w], set(), run)
        if verb in ("cd", "pushd", "popd"):
            return self.chdir(verb, args, st)
        if verb == "eval":
            return self.code_keep(" ".join(atext), st), None
        self.bind(verb, atext)
        if verb in self.funcs:
            return self.call(verb, st), None
        data = self.data_words(verb, args)
        if verb in ("echo", "printf"):
            self.soft_text(_echo_text(atext) if verb == "echo" else _printf_text(atext), run_st)
        kind = self.code_args(verb, args, data, run_st)
        self.scan(args, data, run)
        self.feed_procs(verb, args, kind, run_st)
        docs = self.heredocs(verb, redirs, kind, run_st)
        self.remember_written(verb, args, atext, redirs, docs, run)
        self.feed_docs(docs, kind, self.script_target(verb, args, redirs, run), run_st)
        self.check_written_script(verb, args, redirs, run_st)
        self.paths_of(verb, args, atext, data, docs, run_st)
        return st, None

    def dynamic_verb(self, cw: list[_W], args: list[_W], st: tuple, run: frozenset) -> tuple[tuple, None]:
        if self.soft and cw[0].glob and not cw[0].dyn:
            return st, None
        # every word is read as a path that may be written
        self.scan(cw, set(), run)
        if any(self.protected(t, run, True) for w in args for t in (w.text, *_stand_in(w))):
            raise _Refused(_refuse("read-only", RO_WHY))
        return st, None

    def code_args(self, verb: str, args: list[_W], data: set[int], run_st: tuple) -> str:
        # What the command does with its stdin and arguments (``plain``, ``c``, ``file``, ``stdin``, ``interp``); the
        # code strings it is given (``bash -c``, ``trap``) are read here and counted as data.
        if verb in SHELLS:
            kind, payload = _shell_kind(args)
            if kind == "c" and payload is not None:
                data.add(args.index(payload))
                self.code(payload.text, run_st)
            return kind
        if INTERP.fullmatch(verb):
            return "interp"
        if verb == "trap" and args:
            self.code(args[0].text, run_st)
            data.add(0)
        return "plain"

    def feed_procs(self, verb: str, args: list[_W], kind: str, run_st: tuple) -> None:
        # `bash <(echo ...)`, `python3 <(echo ...)`, `source <(...)`: the script is what the substitution writes
        if kind not in ("file", "stdin", "interp") and verb not in (".", "source"):
            return
        argv = [t for w in args for t in (w.text, *_stand_in(w))]
        for w in args:
            for node in w.proc:
                for text in _produced(node):
                    if kind == "interp":
                        self.interp_text(verb, text, argv, run_st)
                    else:
                        self.feed(text, run_st)

    def heredocs(self, verb: str, redirs: list[_R], kind: str, run_st: tuple) -> list[str]:
        # The texts the command gets on stdin from heredocs and here-strings (a shell reading `< <(...)` is fed here).
        docs: list[str] = []
        for r in redirs:
            if r.op in ("<<", "<<-"):
                docs.append(r.body or "")
            elif r.op == "<<<":
                docs.append(r.target.text)
            elif r.op == "<" and (kind in ("stdin", "interp") or (verb in (".", "source") and r.target.text == "/dev/stdin")):
                for node in r.target.proc:
                    for text in _produced(node):
                        if kind == "interp":
                            self.interp_text(verb, text, [], run_st)
                        else:
                            self.feed(text, run_st)
        return docs

    def interp_text(self, verb: str, text: str, argv: list[str], run_st: tuple) -> None:
        # A script an interpreter reads from stdin or procsub: budget by size, check words, writes, and shell strings.
        self.spend(1 + len(text) // 64)
        self.text_hit(text)
        if self.code_writes_protected(verb, text, argv, run_st[0]):
            raise _Refused(_refuse("read-only", RO_WHY))
        self.script_shell(verb, text, run_st)

    def _check_shell_raw(self, text: str) -> None:
        plain = text.replace("'", "").replace('"', "")
        for cand in (text, plain):
            if PORT_RX.search(cand):
                raise _Refused(_refuse("robot-ports", PORT_WHY))
            if DEV_RX.search(cand):
                raise _Refused(_refuse("dev-server", "no dev servers or watchers on the shared host (inotify budget); "
                                       "build and serve through the product restart"))

    def _fallback_unparsed_shell(self, text: str, run_st: tuple) -> None:
        plain = re.sub(r"[\\'\"]", "", text)
        cwds = run_st[0] | self.late
        for m in re.finditer(r"(?:>>?|&>>?|>\|)\s*([^\s;&|()<>]+)", plain):
            if self.protected(m.group(1), cwds, True):
                raise _Refused(_refuse("read-only", RO_WHY))
        words = [w for w in re.split(r"[\s;&|()<>]+", plain) if w]
        self.soft += 1
        n0 = self.cds
        try:
            for k in range(len(words)):
                self.spend(1)
                seg = words[k:k + 12]
                hit = _verb_hit(seg)
                if hit:
                    raise _Refused(hit)
                self.paths_of(Path(seg[0]).name, [_word(t) for t in seg[1:]], seg[1:], set(), [], (cwds, ()))
        finally:
            self.soft -= 1
            self.cds = n0

    def _run_script_shell(self, text: str, run_st: tuple) -> None:
        self.spend(1 + len(text) // 64)
        self._check_shell_raw(text)
        try:
            self.code(text, run_st)
            return
        except _Unparsed:
            pass
        if "\n" not in text:
            self._fallback_unparsed_shell(text, run_st)
            return
        had_unparsed = False
        for line in text.split("\n"):
            if not line.strip():
                continue
            try:
                self.code(line, run_st)
            except _Unparsed:
                had_unparsed = True
                self._fallback_unparsed_shell(line, run_st)
        if had_unparsed:
            self._fallback_unparsed_shell(text, run_st)

    def script_shell(self, verb: str, text: str, run_st: tuple) -> None:
        if not _script_runs_shell(verb, text):
            return
        self.spend(1 + len(text) // 64)
        for s in _script_strings(verb, text):
            self._run_script_shell(s, run_st)

    def code_writes_protected(self, verb: str, text: str, argv: list[str], run: frozenset) -> bool:
        # One decision for every script given inline, by heredoc, here-string or pipe, in any interpreter: it writes or
        # removes a read-only path it names (including concatenated literals), or one of the command's words.
        if not _writes(verb, text):
            return False
        if any(self.protected(t, run, False) for t in _code_paths(verb, text)):
            return True
        if any(self.protected(t, run, True) for t in argv):
            return True
        return any(
            self.protected(s, run, False)
            for s in _script_strings(verb, text)
            if not any(ch.isspace() for ch in s) and _path_literal(s)
        )

    def feed_docs(self, docs: list[str], kind: str, script_file: str, run_st: tuple) -> None:
        run = run_st[0]
        for text in docs:
            if kind == "stdin":
                self.feed(text, run_st)
            elif kind == "interp":
                self.text_hit(text)
            elif script_file == "sh":  # `cat > run.sh <<EOF`: a script that is written is read as one
                try:
                    self.code(text, run_st)
                except _Unparsed:
                    pass
            elif script_file == "py":
                if any(self.protected(t, run, False) for t in _code_paths("python", text)):
                    raise _Refused(_refuse("read-only", RO_WHY))
                self.script_shell("python", text, run_st)
            else:
                self.soft_text(text, run_st)

    @staticmethod
    def script_target(verb: str, args: list[_W], redirs: list[_R], run: frozenset) -> str:
        # ``sh`` / ``py`` when the command writes its stdin into a file that may be a script (a name that is not a
        #         document or data file), else the empty string.
        names = [r.target.text for r in redirs if r.op in (">", ">>", ">|", "&>", "&>>")]
        if verb == "tee":
            names += [a.text for a in args if not a.text.startswith("-")]
        out = ""
        for name in names:
            ext = Path(name).suffix.lower()
            if ext == ".py":
                out = out or "py"
            elif ext not in DOC_EXT and not name.startswith("/dev/"):
                return "sh"
        return out

    def code_keep(self, text: str, st: tuple) -> tuple:
        # ``eval``: the text runs in this shell, so its cd counts.
        self.depth += 1
        if self.depth > 16:
            self.spend(BUDGET + 1)
        try:
            return self.ev(_parse(text), st)
        finally:
            self.depth -= 1

    def writes_protected(self, verb: str, args: list[_W], atext: list[str], data: set[int], docs: list[str],
                         run: frozenset) -> bool:
        # Whether the verb writes, deletes or moves something onto a path it names that is read-only.
        ops = [w for k, w in enumerate(args) if k not in data and not w.text.startswith("-")]
        every = [t for w in ops for t in (w.text, *_stand_in(w))]

        def any_protected(texts: list[str]) -> bool:
            return any(self.protected(t, run, True) for t in texts)

        if verb in WRITE_VERBS and any_protected(every):
            return True
        if verb in ("cp", "rsync") and ops and (
                any_protected([ops[-1].text, *_stand_in(ops[-1])])
                or (verb == "rsync" and "--remove-source-files" in atext and any_protected(every))):
            return True
        if verb == "sed" and _sed_args(args)[1] and any_protected(every):
            return True
        if verb == "find" and any(a in ("-delete", "-exec", "-execdir") for a in atext) and any_protected(every):
            return True
        return bool(INTERP.fullmatch(verb)) and self.script_writes_protected(verb, args, atext, data, docs, run)

    def script_writes_protected(self, verb: str, args: list[_W], atext: list[str], data: set[int], docs: list[str],
                                run: frozenset) -> bool:
        # An interpreter that rewrites the files it names (``perl -pi``) or runs code that writes a protected path.
        code = _inline_code(verb, atext, data)
        files = [t for k, w in enumerate(args) if k not in data and not w.text.startswith("-") and w.text not in code
                 for t in (w.text, *_stand_in(w))]
        if _in_place(verb, atext) and any(self.protected(t, run, True) for t in files):
            return True
        argv = [t for w in args for t in (w.text, *_stand_in(w))]
        return self.code_writes_protected(verb, "\n".join([*code, *docs]), argv, run)

    def blind_walk(self, verb: str, args: list[_W], atext: list[str], data: set[int], run: frozenset) -> None:
        # A recursive walk that starts above the blind sets reaches them.
        walks = verb in WALKERS or (verb == "ls" and any(re.fullmatch(r"-[a-zA-Z]*R[a-zA-Z]*", a) for a in atext))
        if not walks or self.blind or self.soft:
            return
        for k, w in enumerate(args):
            for t in ([] if k in data or w.text.startswith("-") else (w.text, *_stand_in(w))):
                for c in run:
                    self.spend(1)
                    if BLIND_PARENT.search(_abs_at(t, c)):
                        raise _Refused(_refuse("blind", "walking gold/ or gold/work reaches the blind sets (R11); "
                                               "name a non-blind subfolder"))

    def _store_written(self, targets: list[str], body: str, run: frozenset) -> None:
        if self.soft or not body:
            return
        if len(body) > MAX_INPUT_BYTES:
            self.spend(BUDGET + 1)
        for target in targets:
            for tok in self.spellings(target):
                for c in run:
                    key = _abs_at(tok, c)
                    if key not in self.written and len(self.written) >= 32:
                        evicted = next(iter(self.written))
                        self.written.pop(evicted)
                        self.written_evicted.add(evicted)
                    bucket = self.written.setdefault(key, [])
                    if body in bucket:
                        continue
                    if len(bucket) >= 8:
                        self.written_evicted.add(key)
                        bucket.pop(0)
                    bucket.append(body)

    def remember_written(self, verb: str, args: list[_W], atext: list[str], redirs: list[_R], docs: list[str],
                         run: frozenset) -> None:
        targets = [r.target.text for r in redirs if r.op in (">", ">>", ">|", "&>", "&>>")]
        if verb == "tee":
            targets += [a for a in atext if not a.startswith("-")]
        if not targets:
            return
        chunks = list(docs)
        if verb == "echo":
            chunks.append(_echo_text(atext))
        elif verb == "printf":
            chunks.append(_printf_text(atext))
        if chunks:
            self._store_written(targets, "\n".join(chunks), run)

    def remember_pipe_tee(self, stage: tuple, made: list[str], cwds: frozenset) -> None:
        if not made or self.soft:
            return
        for s in _simples(stage):
            texts = [w.text for w in s[2]]
            i, _c, _s = _unwrap(texts)
            if i >= len(texts) or Path(texts[i]).name != "tee":
                continue
            targets = [a for a in texts[i + 1:] if not a.startswith("-")]
            if targets:
                self._store_written(targets, "\n".join(made), cwds)

    def _written_bodies(self, name: str, cwds: frozenset) -> list[str]:
        out: list[str] = []
        for tok in self.spellings(name):
            for c in cwds:
                path = _abs_at(tok, c)
                if path in self.written_evicted:
                    self.spend(BUDGET + 1)
                out.extend(self.written.get(path, ()))
        return out

    def written_cat(self, stage: tuple, cwds: frozenset) -> list[str]:
        out: list[str] = []
        if not (self.written or self.written_evicted):
            return out
        for s in _simples(stage):
            texts = [w.text for w in s[2]]
            i, _c, _s = _unwrap(texts)
            if i >= len(texts) or Path(texts[i]).name not in ("cat", "head", "tail"):
                continue
            names = [a for a in texts[i + 1:] if not a.startswith("-")]
            names += [r.target.text for r in s[3] if r.op == "<"]
            for name in names:
                out.extend(self._written_bodies(name, cwds))
        return out

    def check_written_script(self, verb: str, args: list[_W], redirs: list[_R], run_st: tuple) -> None:
        is_interp = bool(INTERP.fullmatch(verb))
        if not (self.written or self.written_evicted) or not (is_interp or verb in SHELLS or verb in (".", "source")):
            return
        run = run_st[0]
        argv = [t for w in args for t in (w.text, *_stand_in(w))]
        sources = [r.target.text for r in redirs if r.op == "<"]
        sources += [a.text for a in args if not a.text.startswith("-")]
        for src in sources:
            for body in self._written_bodies(src, run):
                key = ("written", verb, body, tuple(argv), run)
                if key in self.done:
                    continue
                self.done.add(key)
                self.spend(max(1, len(body) // 32))
                if is_interp:
                    self.interp_text(verb, body, argv, run_st)
                else:
                    self.feed(body, run_st)

    def _grep_attached_files(self, args: list[_W], run: frozenset) -> None:
        for w in args:
            attached = _grep_file_arg(w.text)
            if not attached:
                continue
            self.path_hit(attached, run, False)
            if _GLOB.search(attached):
                self.secret_glob(attached, run)
            if w.subs or w.dyn:
                self.secret_names(w, run)

    def paths_of(self, verb: str, args: list[_W], atext: list[str], data: set[int], docs: list[str],
                 run_st: tuple) -> None:
        # What the verb does to the paths it names.
        run = run_st[0]
        if verb in GREPS:
            self._grep_attached_files(args, run)
        if self.writes_protected(verb, args, atext, data, docs, run):
            raise _Refused(_refuse("read-only", RO_WHY))
        if INTERP.fullmatch(verb):
            self.script_shell(verb, "\n".join([*_inline_code(verb, atext, data), *docs]), run_st)
        if verb == "sed":
            for k in sorted(_sed_args(args)[0]):
                self.sed_script(args[k].text, run_st)
        if verb == "find":
            self.find_exec(args, run_st)
        if verb in ("fd", "fdfind"):
            self.fd_exec(args, run_st)
        self.blind_walk(verb, args, atext, data, run)

    def sed_script(self, script: str, run_st: tuple) -> None:
        # A sed script is data except the files it opens and the commands of its ``e`` forms.
        parsed = _sed_script(script)
        if parsed is None:
            self.text_hit(script)  # a script the reader does not know: read it as words
            return
        for path, write in parsed[0]:
            self.text_hit(path)
            self.path_hit(path, run_st[0], write)
        for cmd in parsed[1]:
            self.code(cmd, run_st)

    def fd_exec(self, args: list[_W], run_st: tuple) -> None:
        # ``fd ... -x CMD``: CMD runs on each name, in place of ``{}`` (and its ``{/}`` ``{.}`` kin) or after it.
        texts = [a.text for a in args]
        own, runs = _fd_split(texts)
        names = [_word(t) for t in _lister_names("fd", own)] if runs else []
        for word, start, end in runs:
            run = [*([_word(word)] if word else []), *args[start:end]]
            if not run:
                continue
            self.spend(_joined(run, names, "{"))
            cmd = [x for a in run for x in _placed(a, names, "{")]
            if not any("{" in a.text for a in run):
                cmd += names
            self.spend(len(cmd))
            self.ev(("simple", [], cmd, []), run_st)

    def find_exec(self, args: list[_W], run_st: tuple) -> None:
        # The command of ``-exec`` runs on what the find names: ``{}`` stands for every name of ``_find_names``.
        names = [_word(t) for t in _find_names([a.text for a in args])]
        k = 0
        while k < len(args):
            if args[k].text in ("-exec", "-execdir", "-ok", "-okdir"):
                end = next((j for j in range(k + 1, len(args)) if args[j].text in (";", "+")), len(args))
                if end > k + 1:
                    self.spend(_joined(args[k + 1:end], names, "{}"))
                    cmd = [x for a in args[k + 1:end] for x in _placed(a, names, "{}")]
                    self.spend(len(cmd))  # starts x names x marks words: refused as complex past the budget
                    self.ev(("simple", [], cmd, []), run_st)
                k = end
            k += 1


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


def check_bash(cmd: str, env: dict[str, str]) -> tuple[str, str] | None:
    return _input_limit(cmd) or _scan_bash(cmd, env)


def _scan_bash(cmd: str, env: dict[str, str]) -> tuple[str, str] | None:
    if PORT_RX.search(cmd):
        return _refuse("robot-ports", PORT_WHY)
    if DEV_RX.search(cmd):
        return _refuse("dev-server", "no dev servers or watchers on the shared host (inotify budget); build and "
                       "serve through the product restart")
    try:
        _E(env).run(cmd)
    except _Refused as e:
        return e.hit
    except (_Unparsed, RecursionError) as e:
        return _refuse("unparsed-shell", f"unparsed shell ({e}): the guard cannot read this command, so it cannot "
                       "tell what it does. Put it in a script file (Write tool) and run that file")
    return None


def _check_text(text: str, env: dict[str, str]) -> tuple[str, str] | None:
    if SECRET.search(text) or RI_KEY.search(re.sub(r"[\"'\\]", "", text)):
        return _refuse("secrets", SECRET_WHY)
    if env.get("LEVI_BLIND_ACCESS") != "1":
        norm = re.sub(r"/\./", "/", re.sub(r"/{2,}", "/", text))
        if BLIND.search(norm):
            return _refuse("blind", BLIND_WHY)
    if OTHERS.search(text):
        return _refuse("others", OTHERS_WHY)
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


def _check_ri_search(tool: str, path: str, env: dict[str, str]) -> tuple[str, str] | None:
    if tool == "Grep" and path and re.search(r"(?:^|/)lab/ri(?:/|$)", _abs(path, env)):
        return _refuse("secrets", "searching lab/ri reaches RI's operator key; read the ledger with "
                       "scripts/ri_levi.py status")
    return None


def decide(event: dict, env: dict[str, str] | None = None) -> tuple[str, str] | None:
    data = event.get("tool_input") or {}
    parsed = [data.get(k, "") for k in ("command", "file_path", "notebook_path", "path", "pattern", "url")]
    for text in (*parsed, event.get("cwd") or ""):  # every string parsed below, and the directory paths resolve against
        if hit := _input_limit(str(text)):
            return hit
    return _decide(event, env)


def _decide(event: dict, env: dict[str, str] | None) -> tuple[str, str] | None:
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
        hit = (check_path(path, False, env) or _check_text(str(data.get("pattern", "")) if tool == "Glob" else "", env)
               or _check_ri_search(tool, path, env))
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
