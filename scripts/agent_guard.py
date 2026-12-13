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
import json
import os
import re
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
            "sudo", "doas", "xargs", "uv", "run"}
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
    """A shell form the parser does not read: the command is refused."""


class _W:
    """One word. ``text`` has quotes removed and expansions kept as written; ``dyn`` says an expansion, brace or tilde
    form makes its value unknown; ``subs`` are the command lists inside it (``$( )``, backticks, ``<( )``)."""

    __slots__ = ("dyn", "glob", "proc", "quoted", "stand", "subs", "text")

    def __init__(self) -> None:
        self.text = ""
        self.dyn = self.glob = self.quoted = False
        self.subs: list = []
        self.proc: list = []
        self.stand: list[str] | None = None


class _R:
    """A redirection; a heredoc keeps its ``body`` and whether its delimiter was quoted (``literal``)."""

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
    def __init__(self, text: str, depth: int = 0) -> None:
        self.s, self.n, self.i, self.depth = text, len(text), 0, depth
        self.pending: list[_R] = []  # heredocs whose body starts after the next newline
        self.level = 0

    def peek(self, k: int = 0) -> str:
        j = self.i + k
        return self.s[j] if j < self.n else ""

    def blank(self) -> None:
        """Blanks, line continuations and comments (not newlines)."""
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
            if self.peek() != "\n":
                return
            self.i += 1
            if self.pending:
                self.heredocs()

    def bare(self) -> str:
        """The unquoted run at the cursor, up to a blank or operator: what a reserved word looks like."""
        j, s = self.i, self.s
        while j < self.n and s[j] not in _STOP:
            j += 1
        return "" if j < self.n and s[j] in "'\"\\$`" else s[self.i:j]

    def at_stop(self, stop: frozenset | set) -> bool:
        c = self.peek()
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
        """The command lists inside the text of an unquoted heredoc."""
        w = _W()
        self.read_dq(w, [], None)
        return w.subs

    def program(self) -> tuple:
        node = self.plist(frozenset())
        if self.i < self.n:
            raise _Unparsed(f"unexpected {self.peek()!r}")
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
            c, bg = self.peek(), False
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
            if self.peek() == "|" and self.peek(1) != "|":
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
        w, c = self.bare(), self.peek()
        if w == "!" and self.peek(1) in (" ", "\t", "\n"):
            self.i += 1
            return self._command()
        if c == "(":
            return self.paren()
        if w == "{":
            self.i += 1
            body = self.plist({"}"})
            self.keyword("}")
            return ("group", body, self.redirs())
        if w == "if":
            return self.if_()
        if w in ("while", "until"):
            self.i += len(w)
            cond = self.plist({"do"})
            self.keyword("do")
            body = self.plist({"done"})
            self.keyword("done")
            return ("loop", cond, body, self.redirs())
        if w in ("for", "select"):
            return self.for_(len(w))
        if w == "case":
            return self.case()
        if w == "function":
            self.i += 8
            self.blank()
            name = self.word().text
            self.blank()
            if self.peek() == "(":
                self.i += 1
                self.blank()
                if self.peek() != ")":
                    raise _Unparsed("function definition")
                self.i += 1
            self.newlines()
            return ("func", name, self.command())
        return self.simple()

    def paren(self) -> tuple:
        if self.s.startswith("((", self.i):
            a = self.arith()
            if a is not None:
                return ("simple", [], [a], self.redirs())
        self.i += 1
        body = self.plist({")"})
        if self.peek() != ")":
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

    def for_(self, n: int) -> tuple:
        self.i += n
        self.blank()
        words: list[_W] = []
        if self.s.startswith("((", self.i):
            a = self.arith()
            if a is None:
                raise _Unparsed("for ((")
            words.append(a)
        else:
            self.word()  # the loop variable
            self.newlines()
            if self.bare() == "in":
                self.i += 2
                while True:
                    self.blank()
                    if self.peek() in ("", "\n", ";"):
                        break
                    words.append(self.word())
        self.blank()
        if self.peek() == ";":
            self.i += 1
        self.keyword("do")
        body = self.plist({"done"})
        self.keyword("done")
        return ("loop", words, body, self.redirs())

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
            if self.peek() == "(":
                self.i += 1
            pats = []
            while True:
                self.blank()
                pats.append(self.word())
                self.blank()
                if self.peek() == "|":
                    self.i += 1
                    continue
                break
            if self.peek() != ")":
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
            c = self.peek()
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
                    if self.peek() != ")":
                        raise _Unparsed("function definition")
                    self.i += 1
                    self.newlines()
                    return ("func", words[0].text, self.command())
                raise _Unparsed("unexpected (")
            w = self.word()
            if not words and _ASSIGN.match(w.text):
                assigns.append((w.text.split("=", 1)[0], w))
                continue
            words.append(w)
            if not assigns and len(words) == 1 and w.text == "[[":
                self.test_words(words)
        if not (assigns or words or redirs):
            raise _Unparsed(f"no command at {self.peek()!r}")
        return ("simple", assigns, words, redirs)

    def test_words(self, words: list[_W]) -> None:
        """``[[ ... ]]``: ``&& || < > ( )`` are words in it."""
        while True:
            self.blank()
            c = self.peek()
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
        if self.peek() in ("", "\n", ";", "&", "|", ")", "("):
            raise _Unparsed(f"redirection {op} without a target")
        r = _R(op, self.word())
        if op in ("<<", "<<-"):
            r.literal = r.target.quoted
            self.pending.append(r)
        return r

    def word(self) -> _W:
        s, n = self.s, self.n
        w, t, last = _W(), [], ""
        while self.i < n:
            c = s[self.i]
            if c in " \t\n;&|)":
                break
            if c in "<>":
                if not s.startswith("(", self.i + 1):
                    break
                self.i += 2
                node = self.csub()
                w.subs.append(node)
                w.proc.append(node)
                w.dyn, last = True, ""
                t.append("/dev/fd/63")
                continue
            if c == "(":
                if (last and last in "@?*+!") or (last == "=" and _ASSIGN.fullmatch("".join(t))):
                    t.append(self.group_text(w, "(", ")"))
                    w.dyn = w.glob = True
                    last = ")"
                    continue
                break
            if c == "\\":
                nx = s[self.i + 1:self.i + 2]
                if nx == "\n":
                    self.i += 2
                    continue
                self.i += 2 if nx else 1
                t.append(nx or "\\")
                w.quoted, last = True, ""
            elif c == "'":
                j = s.find("'", self.i + 1)
                if j < 0:
                    raise _Unparsed("unterminated '")
                t.append(s[self.i + 1:j])
                self.i, w.quoted, last = j + 1, True, ""
            elif c == '"':
                self.i += 1
                self.read_dq(w, t, '"')
                w.quoted, last = True, ""
            elif c == "$":
                self.read_dollar(w, t, False)
                last = ""
            elif c == "`":
                self.read_backtick(w, t, False)
                last = ""
            elif c == "~" and (not t or (last and last in "=:" and _ASSIGN.match("".join(t)))):
                self.tilde(w, t)
                last = ""
            else:
                if c in "*?[":
                    w.glob = True
                t.append(c)
                self.i += 1
                last = c
        w.text = "".join(t)
        if not (w.text or w.quoted):
            raise _Unparsed(f"empty word at {self.peek()!r}")
        if "{" in w.text and "}" in w.text and ("," in w.text or ".." in w.text):
            w.dyn = True  # brace expansion
        return w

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
        """Inside double quotes (or an unquoted heredoc body when ``term`` is None) up to the closing quote."""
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
        """The list of a ``$( )`` or ``<( )`` whose opener is already read."""
        if self.depth >= MAX_NESTING + 2:
            raise _Unparsed("nested too deeply")
        self.depth += 1
        node = self.plist({")"})
        self.depth -= 1
        if self.peek() != ")":
            raise _Unparsed("unterminated $(")
        self.i += 1
        return node

    def arith(self) -> _W | None:
        """``((...))`` at the cursor as one word; None (cursor unchanged) when it is no arithmetic. Its text is also read
        as a list, since ``$((a) && (b))`` is a substitution of two subshells."""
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
        """The raw text from the opener ``o`` at the cursor to its matching ``c``; expansions inside add to ``w``."""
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
            elif ch == "'":
                j = s.find("'", self.i + 1)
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
                self.i += 1
                continue
            t.append(s[k:self.i])
        raise _Unparsed(f"unterminated {o}")

    def read_dollar(self, w: _W, t: list, dq: bool) -> None:
        s, i = self.s, self.i
        nx = s[i + 1:i + 2]
        if nx == "(":
            if s.startswith("((", i + 1):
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
            t.append(s[i:self.i])
        elif nx == "{":
            self.i = i + 1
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
            self.i = i + 2
            self.read_dq(w, t, '"')
            w.quoted = True
        elif _VAR.match(s, i + 1):
            m = _VAR.match(s, i + 1)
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
        """``$'...'`` at the cursor (on the ``$``): the string with its escapes decoded."""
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
    return _P(text).program()


def _children(node: tuple) -> list[tuple]:
    k = node[0]
    if k == "list":
        return [n for n, _ in node[1]]
    if k == "andor":
        return [node[1], *(n for _, n in node[2])]
    if k == "pipe":
        return list(node[1])
    if k in ("sub", "group"):
        return [node[1]]
    if k == "if":
        return [x for c, b in node[1] for x in (c, b)] + ([node[2]] if node[2] else [])
    if k == "loop":
        return ([node[1]] if node[1] and node[1][0] == "list" else []) + [node[2]]
    if k == "case":
        return [b for _, b in node[2]]
    if k == "func":
        return [node[2]]
    return []


def _simples(node: tuple):
    """Every simple command in the tree, then those inside the substitutions of its words and redirections."""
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
    "doas": {"-u", "-C"}, "xargs": {"-I", "-P", "-L", "-d", "-E", "-a", "-s", "-n"}, "time": {"-f", "-o"},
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


@functools.lru_cache(maxsize=1 << 16)
def _abs_at(word: str, cwd: str) -> str:
    return os.path.normpath(os.path.join(cwd, os.path.expanduser(word)))


def _braces(word: str) -> list[str]:
    # the words a shell makes of `a{b,c}d` (at most 64)
    m = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not m:
        return [word]
    out: list[str] = []
    for alt in m.group(1).split(","):
        out += _braces(word[:m.start()] + alt + word[m.end():])
    return out[:64]


@functools.lru_cache(maxsize=1 << 14)
def _tokens(word: str) -> tuple[str, ...]:
    # the word, its brace expansions and the pieces of an option with a value (`--file=a:b,c`): each is read as a path
    spelled = _braces(word)
    return tuple(dict.fromkeys([word, *spelled, *(p for s in spelled for p in re.split(r"[=:,]", s) if p)]))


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


def _glob_hit(path: str) -> bool:
    # a glob (`LEVI/.sta*`, `~/.cl*/x`) that can name a read-only root or something inside it
    parts = path.split("/")
    return any(len(parts) >= len(root) and all(_glob_part(p, r) for p, r in zip(parts, root, strict=False))
               for root in _RO_ROOTS)


@functools.lru_cache(maxsize=256)
def _py_paths(text: str) -> tuple[str, ...]:
    """The path-like tokens of a python text that removes or writes something (empty when it does not)."""
    if not re.search(r"rmtree|unlink|os\.remove|write_text|write_bytes|open\([^)]*['\"][wa]", text):
        return ()
    return tuple(dict.fromkeys(PY_PATHS.findall(text)))


def _lines(text: str) -> list[str]:
    """The lines of a text, a line that ends in an odd number of backslashes joined to the next."""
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


def _word(text: str) -> _W:
    w = _W()
    w.text = text
    return w


def _prose(text: str) -> bool:
    return any(ch.isspace() for ch in text)


def _unescape(text: str) -> str:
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
    """What ``printf FORMAT ARGS`` writes, close enough to read it as a script."""
    if not args:
        return ""
    fmt, rest = _unescape(args[0]), iter(args[1:])
    out, left = [], len(args) - 1
    specs = len(_SPEC.findall(fmt))
    for _ in range(1 + (-(-left // specs) if specs else 0)):
        out.append(_SPEC.sub(lambda m: next(rest, ""), fmt).replace("%%", "%"))
    return "".join(out)


def _unwrap(texts: list[str]) -> tuple[int, tuple[int, str | None] | None, list[str]]:
    """Index of the command word behind assignments and wrappers (``env``, ``nice`` ... and their options), the
    directory of ``env -C`` (the index of the word that holds it, and its text when attached to the option), and the
    strings of ``env -S``."""
    i, chdir, split, n = 0, None, [], len(texts)
    while i < n:
        w = texts[i]
        name = Path(w).name
        if _ASSIGN.match(w):
            i += 1
        elif name in WRAPPERS:
            i += 1
            takes = WRAP_OPTS.get(name, set())
            while i < n and (texts[i].startswith("-") or _NUMERIC.fullmatch(texts[i])):
                o, step = texts[i], 1
                if o in takes:
                    step = 2
                elif name == "env" and re.fullmatch(r"-[a-zA-Z]+", o):  # a cluster: -iC DIR, -CDIR, -uX
                    for j, ch in enumerate(o[1:], 1):
                        if ch in "CuS":
                            step = 1 if o[j + 1:] else 2
                            break
                if name == "env":
                    if o in ("-C", "--chdir") or (re.fullmatch(r"-[a-zA-Z]*C", o) and step == 2):
                        chdir = (i + 1, None) if i + 1 < n else None
                    elif o.startswith("--chdir="):
                        chdir = (i, o.split("=", 1)[1])
                    elif re.fullmatch(r"-[a-zA-Z]*C.+", o):  # -CDIR
                        chdir = (i, o.split("C", 1)[1])
                    elif o in ("-S", "--split-string") and i + 1 < n:
                        split.append(texts[i + 1])
                i += step
        else:
            break
    return i, chdir, split


def _verb_hit(seg: list[str]) -> tuple[str, str] | None:
    """What a command is, wherever it runs: bun-only, kill-f, push, git config (``seg`` without wrappers)."""
    verb, args = Path(seg[0]).name, seg[1:]
    if verb in ("npm", "yarn", "pnpm", "npx"):
        return _refuse("bun-only", "this repository uses bun only (LEVI/.runtime/bun-linux-x64/bun)")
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


def _is_deploy_push(seg: list[str]) -> bool:
    verb, args = Path(seg[0]).name, seg[1:]
    return verb == "deploy_push.sh" or seg[0].endswith("/deploy_push.sh") or (
        verb in ("bash", "sh") and bool(args) and args[0].endswith("deploy_push.sh"))


def _shell_kind(args: list[_W]) -> tuple[str, _W | None]:
    """How a shell is used: ``c`` (the string after -c), ``file`` (a script) or ``stdin`` (it reads its script)."""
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
    """The script text a pipe or a procsub carries out of ``node``: what its echo / printf write, its heredocs and
    here-strings."""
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


def _stand_in(w: _W) -> list[str]:
    """The words of the commands inside a word's substitutions: ``rm -rf $(find LEVI/.state -name x)`` removes what
    the find names."""
    if w.stand is None:
        w.stand = [x.text for sub in w.subs for s in _simples(sub) for x in s[2][1:] if not x.text.startswith("-")]
    return w.stand


def _sed_args(args: list[_W]) -> tuple[set[int], bool]:
    """Indexes of the sed script words, and whether it edits in place."""
    scripts, in_place, i, have_e = set(), False, 0, False
    first_plain = None
    while i < len(args):
        a = args[i].text
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            in_place = in_place or name == "--in-place"
            if name == "--expression":
                if "=" in a:
                    scripts.add(i)
                elif i + 1 < len(args):
                    scripts.add(i + 1)
                    i += 1
                have_e = True
            elif name in ("--file", "--line-length") and "=" not in a:
                i += 1
            elif name == "--file":
                have_e = True
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:], 1):
                if ch == "i":
                    in_place = True
                    break
                if ch == "e":
                    have_e = True
                    if a[j + 1:]:
                        scripts.add(i)
                    elif i + 1 < len(args):
                        scripts.add(i + 1)
                        i += 1
                    break
                if ch in "fl":
                    have_e = have_e or ch == "f"
                    if not a[j + 1:]:
                        i += 1
                    break
        elif first_plain is None:
            first_plain = i
        i += 1
    if not have_e and first_plain is not None:
        scripts.add(first_plain)
    return scripts, in_place


def _sed_script(script: str) -> tuple[list[tuple[str, bool]], list[str]] | None:
    """The files a sed script names (``w FILE``, ``r FILE``, ``s///w FILE``; True when written) and the commands of its
    ``e`` forms; None when the script is not read."""
    files: list[tuple[str, bool]] = []
    execs: list[str] = []
    i, n = 0, len(script)

    def delimited(pos: int, d: str) -> int:
        while pos < n and script[pos] != d:
            pos += 2 if script[pos] == "\\" else 1
        return pos

    def eol(pos: int) -> int:
        j = script.find("\n", pos)
        return n if j < 0 else j

    while i < n:
        c = script[i]
        if c in " \t\n;{}":
            i += 1
            continue
        while i < n and script[i] in " \t" or (i < n and script[i] in "0123456789$,~+!"):
            i += 1
        if i < n and script[i] in "/\\":  # a regex address
            d = script[i + 1] if script[i] == "\\" and i + 1 < n else "/"
            i = delimited(i + (2 if script[i] == "\\" else 1), d) + 1
            while i < n and script[i] in "IM,!0123456789$~+ \t":
                i += 1
                if script[i - 1] == "," and i < n and script[i] in "/\\":
                    d = script[i + 1] if script[i] == "\\" and i + 1 < n else "/"
                    i = delimited(i + (2 if script[i] == "\\" else 1), d) + 1
        if i >= n:
            break
        c = script[i]
        i += 1
        if c in "sy":
            if i >= n:
                return None
            d = script[i]
            i = delimited(delimited(i + 1, d) + 1, d) + 1
            if c == "s":
                while i < n and script[i] not in ";\n}#":
                    if script[i] == "e":
                        return None
                    if script[i] == "w":
                        j = eol(i)
                        files.append((script[i + 1:j].strip(), True))
                        i = j
                        break
                    i += 1
        elif c in "wWrR":
            j = eol(i)
            files.append((script[i:j].strip(), c in "wW"))
            i = j
        elif c == "e":
            j = eol(i)
            execs.append(script[i:j].strip())
            i = j
        elif c in "aic":
            while i < n and script[i] != "\n":
                i += 2 if script[i] == "\\" else 1
        elif c in ":btT":
            while i < n and script[i] not in ";\n}":
                i += 1
        elif c in "qQlL":
            while i < n and script[i] in " \t0123456789":
                i += 1
        elif c == "#":
            i = eol(i)
        elif c not in "=dDgGhHnNpPxzF":
            return None
    return files, execs


class _E:
    """One command's evaluation. A state is ``(cwds, stack)``: every directory the command may be running in, and the
    ``pushd`` stack. After a ``cd`` the shell may not have moved (the target may not exist), so a ``cd`` adds its
    target to the set; the command after ``cd X &&`` runs in X only, and after ``a || b`` a ``&&`` runs in what either
    side left. A ``cd`` the guard cannot follow (``cd -``, ``cd $VAR``, a ``cd`` in a loop, ``popd``) or that a pipe
    stage may have run elsewhere leaves the state UNKNOWN: every directory reached so far, the session directory, the
    workspace and LEVI. A subshell, ``$( )`` and a child shell keep their ``cd`` to themselves. The command runs
    twice: the second pass also reads redirect targets and the strings a shell gets from every directory the first one
    reached (a loop, a function or a later ``cd`` can run them there)."""

    def __init__(self, env: dict[str, str]) -> None:
        self.env = env
        self.pwd = env.get("PWD", os.getcwd())
        self.blind = env.get("LEVI_BLIND_ACCESS") == "1"
        self.reach = {self.pwd}
        self.base = frozenset({self.pwd, str(WORKSPACE)})  # a relative path is also read from here, whatever cd ran
        self.funcs: dict[str, tuple] = {}
        self.live: set[str] = set()
        self.units = BUDGET
        self.cds = 0
        self.depth = 0
        self.soft = 0  # >0 while reading text that is data: only what a command would do counts, not what a word says
        self.late: frozenset = frozenset()
        self.done: set[tuple] = set()
        self.okst: tuple | None = None

    def run(self, cmd: str) -> None:
        """Two passes: the second also reads redirect targets and the strings given to a shell from every directory the
        first one reached, since a loop, a function or a later ``cd`` can run them there."""
        tree = _parse(cmd)
        start = (frozenset([self.pwd]), ())
        self.ev(tree, start)
        self.late = frozenset(self.reach)
        self.funcs, self.live, self.units, self.done = {}, set(), BUDGET, set()
        self.ev(tree, start)

    # -- limits and states ---------------------------------------------------------------------------------------
    def spend(self, n: int = 1) -> None:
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
        return frozenset(self.reach | {str(WORKSPACE), str(PRODUCT), self.pwd}), ()

    @staticmethod
    def join(a: tuple, b: tuple) -> tuple:
        return a[0] | b[0], a[1] if a[1] == b[1] else ()

    def local(self, node: tuple, st: tuple) -> tuple:
        """Run ``node`` in a subshell, a substitution or a child shell: its ``cd`` does not reach the caller."""
        n0 = self.cds
        self.ev(node, st)
        self.cds = n0
        return st

    def code(self, text: str, st: tuple) -> tuple:
        """Run text a shell reads (``bash -c``, a piped script, a heredoc given to a shell) in a copy of the state."""
        st = (st[0] | self.late, st[1])
        key = (text, st, self.soft)
        if key in self.done:  # the same text from the same place was read and passed already
            return st
        self.done.add(key)
        self.depth += 1
        if self.depth > 16:
            self.spend(BUDGET + 1)
        try:
            return self.local(_parse(text), st)
        finally:
            self.depth -= 1

    def soft_text(self, text: str, st: tuple) -> None:
        """Text that is data (an echo, a heredoc given to cat) is still a script if it reads like one: each command in
        it is checked for what it does (push, kill, a write into a read-only place), not for the words it names."""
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
        """Script text that a pipe, a here-document or a here-string gives to a shell: read as shell, and, since a
        quoted or escaped operator word becomes an operator once the shell reads it, every run of up to twelve words
        is also taken for a command and every ``>`` for a redirection."""
        self.code(text, st)
        plain = re.sub(r"[\\'\"]", "", text)
        cwds = st[0] | self.late | self.base
        for m in re.finditer(r"(?:>>?|&>>?|>\|)\s*([^\s;&|()<>]+)", plain):
            if self.protected(m.group(1), cwds):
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

    def protected(self, word: str, cwds: frozenset) -> bool:
        if not word or word.startswith("-"):
            return False
        for tok in _tokens(word):
            for c in cwds | self.base:
                self.spend()
                a = _abs_at(tok, c)
                if READ_ONLY.search(a) or (_GLOB.search(tok) and _glob_hit(a)):
                    return True
        return False

    def path_hit(self, word: str, cwds: frozenset, write: bool) -> None:
        """``word`` read as a path from every directory the command may run in."""
        if self.soft and not write:
            return
        for tok in _tokens(word):
            for c in cwds | self.base:
                self.spend()
                a = _abs_at(tok, c)
                if write and READ_ONLY.search(a):
                    why = ("read-only", RO_WHY)
                elif SECRET.search(a):
                    why = ("secrets", SECRET_WHY)
                elif not self.blind and BLIND.search(a):
                    why = ("blind", BLIND_WHY)
                elif OTHERS.search(a):
                    why = ("others", OTHERS_WHY)
                else:
                    continue
                note = "" if c in self.base else f" (read from {c}, where a cd in this command may leave it)"
                raise _Refused(_refuse(why[0], why[1] + note))

    def scan(self, ws: list[_W], data: set[int], cwds: frozenset) -> None:
        if self.soft:
            return
        for k, w in enumerate(ws):
            if k in data:
                continue
            self.text_hit(w.text)
            if not (w.text.startswith("-") and "=" not in w.text):
                self.path_hit(w.text, cwds, False)

    # -- the tree ------------------------------------------------------------------------------------------------
    def ev(self, node: tuple, st: tuple) -> tuple:
        self.spend()
        self.okst = None
        out = getattr(self, "ev_" + node[0])(node, st)
        if node[0] != "simple":
            self.okst = None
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
        for op, child in node[2]:
            cur = self.ev(child, succ if op == "&&" else fail)
            ok = self.okst or cur
            succ, fail = (ok, self.join(fail, cur)) if op == "&&" else (self.join(succ, ok), cur)
        self.okst = None
        return self.join(succ, fail)

    def ev_pipe(self, node: tuple, st: tuple) -> tuple:
        stages = node[1]
        last_shell = max((k for k, s in enumerate(stages) if any(_stdin_shell(x) for x in _simples(s))), default=-1)
        for k in range(last_shell):
            for text in _produced(stages[k]):
                self.feed(text, st)
        n0, start = self.cds, st
        for s in stages[:-1]:
            self.ev(s, start)
            if self.cds != n0:  # a stage that moved: the guard does not know where the next one runs
                start = self.unknown()
        out = self.ev(stages[-1], start)
        return self.join(out, self.unknown()) if self.cds != n0 else out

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
            cur = self.ev(head, st)
        else:
            for w in head:
                for s in w.subs:
                    self.sub(s, st)
            self.scan(head, set(), st[0])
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
        out, ok = self.simple(node, st)
        self.okst = ok
        return out

    def target_dirs(self, w: _W | None, tail: str | None, cwds: frozenset) -> frozenset | None:
        """Where ``cd TARGET`` goes from every directory in ``cwds``; None when the target is not known."""
        t = tail if tail is not None else (w.text if w else str(HOME))
        if (w is not None and (w.dyn or w.glob)) or _STACKARG.fullmatch(t) or t == "-" or t.startswith("~"):
            return None
        self.spend(len(cwds))
        new = frozenset(_abs_at(t, c) for c in cwds)
        self.widen(new)
        return new

    def simple(self, node: tuple, st: tuple) -> tuple[tuple, tuple | None]:
        """The state after the command, and the one a ``&&`` successor starts from when that differs (a ``cd``)."""
        _, assigns, words, redirs = node
        cwds = st[0]
        for _name, v in assigns:
            if not _prose(v.text):
                self.text_hit(v.text)
        for r in redirs:
            self.redir_path(r, cwds)
        if not words:
            return st, None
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
        """Indexes of the arguments that are data (prose, a sed script), not paths to check."""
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
        sure = len(pos) <= 1 and not (first is not None and (first.dyn or first.glob))
        if verb == "popd" or (verb == "pushd" and first is None) or (first is not None and _STACKARG.fullmatch(first.text)):
            if stack and not pos:
                new = stack[0]
                self.widen(new)
                if verb == "popd":  # the stack may not be what the guard followed: every directory reached so far
                    return (new | frozenset(self.reach), stack[1:]), None
                return (new, (cwds, *stack[1:])), None
            return self.unknown(), None
        new = self.target_dirs(first, None, cwds)
        if new is None:
            return self.unknown(), None
        pushed = (cwds, *stack) if verb == "pushd" else stack
        return (new | cwds, pushed), ((new, pushed) if sure else None)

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
        verb = Path(verb_w.text).name
        atext = [a.text for a in args]
        if verb_w.dyn or verb_w.glob:  # a command word from an expansion: no verb rule applies, so read every word
            self.scan(cw, set(), run)  # as a path that may be written
            if any(self.protected(t, run) for w in args for t in (w.text, *_stand_in(w))):
                raise _Refused(_refuse("read-only", RO_WHY))
            return st, None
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
        if verb in self.funcs:
            return self.call(verb, st), None
        data = self.data_words(verb, args)
        if verb in ("echo", "printf"):
            self.soft_text(_echo_text(atext) if verb == "echo" else _printf_text(atext), run_st)
        kind = "plain"
        if verb in SHELLS:
            kind, payload = _shell_kind(args)
            if kind == "c" and payload is not None:
                data.add(args.index(payload))
                self.code(payload.text, run_st)
        elif INTERP.fullmatch(verb):
            kind = "interp"
        elif verb == "trap" and args:
            self.code(args[0].text, run_st)
            data.add(0)
        self.scan(args, data, run)
        for w in args:
            for node in w.proc:  # `bash <(echo ...)`, `source <(...)`: the script is what the substitution writes
                if kind in ("file", "stdin") or verb in (".", "source"):
                    for text in _produced(node):
                        self.feed(text, run_st)
        docs: list[str] = []
        for r in redirs:
            if r.op in ("<<", "<<-"):
                docs.append(r.body or "")
            elif r.op == "<<<":
                docs.append(r.target.text)
            elif r.op == "<" and (kind == "stdin" or (verb in (".", "source") and r.target.text == "/dev/stdin")):
                for node in r.target.proc:
                    for text in _produced(node):
                        self.feed(text, run_st)
        script_file = self.script_target(verb, args, redirs, run)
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
            elif script_file == "py" and any(self.protected(t, run) for t in _py_paths(text)):
                raise _Refused(_refuse("read-only", RO_WHY))
            else:
                self.soft_text(text, run_st)
        self.paths_of(verb, args, atext, data, docs, run_st)
        return st, None

    @staticmethod
    def script_target(verb: str, args: list[_W], redirs: list[_R], run: frozenset) -> str:
        """``sh`` / ``py`` when the command writes its stdin into a file that may be a script (a name that is not a
        document or data file), else the empty string."""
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
        """``eval``: the text runs in this shell, so its cd counts."""
        self.depth += 1
        if self.depth > 16:
            self.spend(BUDGET + 1)
        try:
            return self.ev(_parse(text), st)
        finally:
            self.depth -= 1

    def paths_of(self, verb: str, args: list[_W], atext: list[str], data: set[int], docs: list[str],
                 run_st: tuple) -> None:
        """What the verb does to the paths it names."""
        run = run_st[0]
        ops = [w for k, w in enumerate(args) if k not in data and not w.text.startswith("-")]
        every = [t for w in ops for t in (w.text, *_stand_in(w))]

        def any_protected(texts: list[str]) -> bool:
            return any(self.protected(t, run) for t in texts)

        ro = _refuse("read-only", RO_WHY)
        if verb in WRITE_VERBS and any_protected(every):
            raise _Refused(ro)
        if verb in ("cp", "rsync") and ops and (
                any_protected([ops[-1].text, *_stand_in(ops[-1])])
                or (verb == "rsync" and "--remove-source-files" in atext and any_protected(every))):
            raise _Refused(ro)
        if verb == "sed":
            _scripts, in_place = _sed_args(args)
            if in_place and any_protected(every):
                raise _Refused(ro)
            for k in sorted(_scripts):
                self.sed_script(args[k].text, run_st)
        if verb == "find":
            if any(a in ("-delete", "-exec", "-execdir") for a in atext) and any_protected(every):
                raise _Refused(ro)
            self.find_exec(args, run_st)
        if INTERP.fullmatch(verb) and verb.startswith("python"):
            text = "\n".join([*(a for k, a in enumerate(atext) if k not in data), *docs])
            if any_protected(list(_py_paths(text))):
                raise _Refused(ro)
        walks = verb in WALKERS or (verb == "ls" and any(re.fullmatch(r"-[a-zA-Z]*R[a-zA-Z]*", a) for a in atext))
        if walks and not self.blind and not self.soft:
            for t in every:
                for c in run:
                    self.spend()
                    if BLIND_PARENT.search(_abs_at(t, c)):
                        raise _Refused(_refuse("blind", "walking gold/ or gold/work reaches the blind sets (R11); "
                                               "name a non-blind subfolder"))

    def sed_script(self, script: str, run_st: tuple) -> None:
        """A sed script is data except the files it opens and the commands of its ``e`` forms."""
        parsed = _sed_script(script)
        if parsed is None:
            self.text_hit(script)  # a script the reader does not know: read it as words
            return
        for path, write in parsed[0]:
            self.text_hit(path)
            self.path_hit(path, run_st[0], write)
        for cmd in parsed[1]:
            self.code(cmd, run_st)

    def find_exec(self, args: list[_W], run_st: tuple) -> None:
        k = 0
        while k < len(args):
            if args[k].text in ("-exec", "-execdir", "-ok", "-okdir"):
                end = next((j for j in range(k + 1, len(args)) if args[j].text in (";", "+")), len(args))
                if end > k + 1:
                    self.ev(("simple", [], args[k + 1:end], []), run_st)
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
