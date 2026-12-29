#!/usr/bin/env python3
"""ewk - evidence / guard / route helper for the engineering-workflow skill.

Stdlib only, Python >= 3.9, Windows + POSIX. Subcommands:
  run    run one command with a timeout and append a bound evidence record
  check  re-validate an evidence file against the current repository state
  guard  mechanical diff checks (protected paths, mojibake, BOM, PS 5.1 hygiene, local paths, secrets, instruction budget)
  route  advisory Fast/Standard/Critical tier from a change set

Evidence binding and consistency checking, not cryptographic attestation: records are plain JSON
and can be edited by hand. Concurrent agents must each write their own --evidence file.

Exit codes: 0 ok | 1 violation or failed check | 2 usage/evidence unreadable or
cannot be determined (never a pass) | 124 timeout (run only).
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time

STATUSES = {"PASS", "FAIL", "BLOCKED", "NOT_RUN", "NOT_APPLICABLE", "PENDING"}
NOTE_REQUIRED = {"BLOCKED", "NOT_RUN", "NOT_APPLICABLE", "PENDING"}
TAIL_CHARS = 800


# ----------------------------------------------------------------- git helpers
def git(repo, *args):
    try:
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, env=env)
    except OSError:
        return None


def _git_parallel(repo, calls):
    """Run independent read-only git calls concurrently without leaking handles."""
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    procs = []
    results = [None] * len(calls)
    try:
        for args in calls:
            procs.append(subprocess.Popen(["git", "-C", repo, *args], stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=env))
        for idx, proc in enumerate(procs):
            with proc:
                out, err = proc.communicate()
                results[idx] = subprocess.CompletedProcess(proc.args, proc.returncode, out, err)
    except OSError:
        for proc in procs:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.communicate()
            except OSError:
                pass
        return [None] * len(calls)
    return results


def _norm(p):
    return os.path.normcase(os.path.realpath(p))


def in_git_repo(repo):
    """True if repo is inside a git work tree, or git is unusable but a .git exists above it."""
    r = git(repo, "rev-parse", "--is-inside-work-tree")
    if r is not None and r.returncode == 0:
        return True
    d = os.path.abspath(repo)
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return True  # a git repo whose state git cannot report: not the same as "no git"
        parent = os.path.dirname(d)
        if parent == d:
            return False
        d = parent


def state_id(repo, exclude=(), _depth=0):
    """HEAD plus a hash of pending state, or None when state is unavailable."""
    r = git(repo, "rev-parse", "--show-toplevel", "HEAD")
    if r is None or r.returncode != 0:
        return None
    root_raw, _, head = r.stdout.removesuffix(b"\n").rpartition(b"\n")
    if not root_raw or not re.fullmatch(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})", head):
        return None
    root = os.fsdecode(root_raw)
    if _depth and _norm(root) != _norm(repo):
        return None  # an uninitialized submodule may resolve to its parent
    skip = {_norm(p) for p in exclude}

    h = hashlib.sha256()
    dirty = False

    def add(kind, *parts):
        h.update(kind)
        for part in parts:
            h.update(len(part).to_bytes(8, "big"))
            h.update(part)

    diff_flags = ("--binary", "--no-ext-diff", "--no-textconv")
    index, worktree, listing = _git_parallel(root, (
        ("diff", "--cached", "HEAD", *diff_flags, "--ignore-submodules=dirty"),
        ("diff", *diff_flags, "--ignore-submodules=all"),
        ("ls-files", "-t", "--stage", "--cached", "--others", "--exclude-standard", "-z"),
    ))
    for kind, diff in ((b"I", index), (b"W", worktree)):
        if diff is None or diff.returncode != 0:
            return None
        if diff.stdout:
            add(kind, diff.stdout)
            dirty = True

    if listing is None or listing.returncode != 0:
        return None
    untracked, gitlinks = [], []
    for entry in listing.stdout.split(b"\0"):
        if not entry:
            continue
        tag, payload = entry[:2], entry[2:]
        if tag == b"? ":
            untracked.append(payload)
        elif tag not in (b"H ", b"M ", b"S "):
            return None
        elif payload.startswith(b"160000 "):
            gitlinks.append(payload)
    for raw in sorted(untracked):
        rel = os.fsdecode(raw)
        path = os.path.join(root, rel)
        git_path = rel.replace("\\", "/") if os.name == "nt" else rel
        if _norm(path) in skip or ".ewk" in git_path.split("/"):
            continue
        try:
            attrs = os.lstat(path)
            mode = attrs.st_mode
            if stat.S_ISLNK(mode):
                add(b"L", raw, os.fsencode(os.readlink(path)))
            elif stat.S_ISREG(mode):
                execute = mode & 0o111
                if execute:
                    add(b"X", bytes([execute]))
                # Preserve length framing without allocating the entire file.
                add(b"U", raw)
                h.update(attrs.st_size.to_bytes(8, "big"))
                with open(path, "rb") as f:
                    for block in iter(lambda: f.read(1024 * 1024), b""):
                        h.update(block)
                    if f.tell() != attrs.st_size:
                        return None
            else:
                return None
        except OSError:
            return None
        dirty = True

    for ent in gitlinks:
        metadata, raw = ent.split(b"\t", 1)
        _, oid, stage = metadata.split()
        sub = os.path.join(root, os.fsdecode(raw))
        if stage != b"0" or _depth >= 4 or not os.path.isdir(sub) or os.path.islink(sub):
            return None
        sid = state_id(sub, exclude, _depth + 1)
        if sid is None:
            return None
        child = sid.encode("ascii")
        add(b"S", ent, child)
        dirty = dirty or child != oid
    return head.decode("ascii") + ("+" + h.hexdigest()[:12] if dirty else "")


# ------------------------------------------------------------- evidence store
def load_evidence(path):
    if not os.path.exists(path):
        return {"version": 1, "records": []}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        raise ValueError("evidence file must be an object with a 'records' list")
    return data


def append_evidence(path, expected, record):
    tmp = path + ".tmp"
    stream = open(tmp, "x", encoding="utf-8", newline="\n")
    try:
        with stream:
            if load_evidence(path) != expected:
                raise ValueError("evidence changed during the command; use a separate evidence file")
            data = {**expected, "records": [*expected["records"], record]}
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        for delay in (0.04, 0.08, 0.16, 0.32, 0.64, None):
            try:
                os.replace(tmp, path)
                return
            except OSError as exc:
                if delay is None or getattr(exc, "winerror", None) not in {5, 32, 33}:
                    raise
                time.sleep(delay)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def input_hashes(repo, paths, evidence):
    """Fingerprint explicitly selected files relative to the target repository."""
    excluded = {_norm(evidence), _norm(evidence + ".tmp")}
    result = {}
    for name in paths:
        path = os.path.join(repo, name)
        try:
            if _norm(path) in excluded or not stat.S_ISREG(os.lstat(path).st_mode):
                raise ValueError("expected a regular file separate from the evidence")
            digest = hashlib.sha256()
            with open(path, "rb") as source:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(block)
            result[name] = digest.hexdigest()
        except (OSError, ValueError) as err:
            raise ValueError(f"cannot fingerprint input {name!r}: {err}") from err
    return result


def input_directory(repo, recorded_cwd, paths):
    """Keep relative inputs tied to the command's directory within this worktree."""
    if not recorded_cwd or all(os.path.isabs(path) for path in paths):
        return repo
    if not isinstance(recorded_cwd, str) or not os.path.isabs(recorded_cwd):
        raise ValueError("invalid recorded input directory")
    if _norm(repo) == _norm(recorded_cwd):
        return repo
    current = git(repo, "rev-parse", "--show-toplevel")
    original = git(recorded_cwd, "rev-parse", "--show-toplevel")
    if not current or not original or current.returncode or original.returncode:
        raise ValueError("recorded input directory is unavailable")
    current_root = os.fsdecode(current.stdout.removesuffix(b"\n"))
    original_root = os.fsdecode(original.stdout.removesuffix(b"\n"))
    if _norm(current_root) != _norm(original_root):
        raise ValueError("recorded relative input belongs to a different worktree")
    return recorded_cwd


def kill_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def cmd_run(a):
    if not a.cmd:
        print("ewk run: command missing after --", file=sys.stderr)
        return 2
    cmd = list(a.cmd)
    repo = os.path.abspath(a.repo)
    executable = os.path.join(repo, cmd[0]) if os.path.dirname(cmd[0]) else cmd[0]
    exe = shutil.which(executable)
    ev_path = os.path.abspath(a.evidence)
    try:
        data = load_evidence(ev_path)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"ewk run: cannot read evidence file: {e}", file=sys.stderr)
        return 2
    if any(not isinstance(r, dict) for r in data["records"]):
        print("ewk run: evidence contains a malformed record", file=sys.stderr)
        return 2
    if any(r.get("id") == a.id for r in data["records"]):
        print(f"ewk run: id '{a.id}' already recorded; use a new id", file=sys.stderr)
        return 2
    evidence_temp = ev_path + ".tmp"
    if os.path.lexists(evidence_temp):
        print(f"ewk run: evidence write already in progress or interrupted: {evidence_temp}", file=sys.stderr)
        return 2
    evidence_paths = (ev_path, evidence_temp)
    before = state_id(repo, evidence_paths)
    is_git = before is not None or in_git_repo(repo)
    started = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    t0 = time.monotonic()
    note = a.note or ""
    tail = ""
    inputs = {}
    try:
        inputs = input_hashes(repo, a.input, ev_path)
        input_error = None
    except ValueError as err:
        input_error = str(err)
    if input_error is not None:
        code, status = 2, "BLOCKED"
        note = " ".join(filter(None, (note, input_error)))
    elif exe is None:
        code, status = 127, "BLOCKED"
        note = (note + " " if note else "") + f"executable not found: {cmd[0]}"
    else:
        kw = {"cwd": repo, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        try:
            proc = subprocess.Popen([os.path.abspath(exe), *cmd[1:]], **kw)
        except OSError as err:
            code, status = 126, "BLOCKED"
            note = " ".join(filter(None, (note, f"executable could not start: {err}")))
        else:
            try:
                out, _ = proc.communicate(timeout=a.timeout)
                code = proc.returncode
                status = "PASS" if code == 0 else "FAIL"
            except subprocess.TimeoutExpired:
                kill_tree(proc)
                try:
                    out, _ = proc.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    out = b""
                code, status = 124, "FAIL"
                note = (note + " " if note else "") + f"timeout after {a.timeout}s; process tree killed"
            tail = out.decode("utf-8", "replace")[-TAIL_CHARS:]
    after = state_id(repo, evidence_paths)
    if status == "PASS" and is_git and (before is None or after is None):
        status = "FAIL"
        note = (note + " " if note else "") + "git state could not be determined; refusing to record PASS"
        code = code or 1
    elif status == "PASS" and before != after:
        status = "FAIL"
        note = (note + " " if note else "") + (
            "command changed the working tree, so this PASS does not describe the resulting state; "
            "re-run (ignore build outputs in .gitignore)")
        code = code or 1
    if status == "PASS" and inputs:
        try:
            current_inputs = input_hashes(repo, inputs, ev_path)
            if current_inputs != inputs:
                changed = next(name for name in inputs if inputs[name] != current_inputs[name])
                raise ValueError(f"input changed during verification: {changed!r}")
        except ValueError as err:
            code, status = 1, "FAIL"
            note = " ".join(filter(None, (note, str(err))))
    rec = {
        "id": a.id,
        "cmd": cmd,
        "cwd": repo,
        "exit_code": code,
        "status": status,
        "started_utc": started,
        "duration_s": round(time.monotonic() - t0, 3),
        "timeout_s": a.timeout,
        "state": after,
        "mutated_tree": before != after,
        "note": note,
        "output_tail": tail,
    }
    if inputs:
        rec["inputs"] = inputs
    try:
        append_evidence(ev_path, data, rec)
    except (OSError, ValueError) as err:
        print(f"ewk run: cannot append evidence: {err}", file=sys.stderr)
        return 2
    print(f"[{status}] {a.id} exit={code} {rec['duration_s']}s state={after or 'unbound'}")
    return code


def cmd_check(a):
    ev_path = os.path.abspath(a.evidence)
    try:
        data = load_evidence(ev_path)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"ewk check: cannot read evidence file: {e}", file=sys.stderr)
        return 2
    if not os.path.exists(ev_path):
        print("ewk check: evidence file does not exist", file=sys.stderr)
        return 2
    repo = os.path.abspath(a.repo)
    cur = state_id(repo, (ev_path, ev_path + ".tmp"))
    problems, seen = [], {}
    bound = set()
    for r in data["records"]:
        if not isinstance(r, dict):
            problems.append(f"malformed record: {r!r}")
            continue
        rid = r.get("id")
        if not isinstance(rid, str) or not rid:
            problems.append(f"{rid!r}: record needs a non-empty string id")
            continue
        if rid in seen:
            problems.append(f"{rid}: duplicate record id")
            continue
        seen[rid] = r
        st = r.get("status")
        if not isinstance(st, str) or st not in STATUSES:
            problems.append(f"{rid}: invalid status {st!r}")
            continue
        if st in NOTE_REQUIRED and not str(r.get("note", "")).strip():
            problems.append(f"{rid}: status {st} needs a note explaining why")
        if st == "PASS":
            code = r.get("exit_code")
            cmd = r.get("cmd")
            if (type(code) is not int or code != 0 or not isinstance(cmd, list) or not cmd
                    or not cmd[0] or not all(isinstance(arg, str) for arg in cmd)):
                problems.append(f"{rid}: PASS without cmd and exit_code 0 is not evidence")
            elif r.get("state") is None:
                if not a.allow_unbound or cur is not None or in_git_repo(repo):
                    problems.append(f"{rid}: PASS is not bound to a git state (--allow-unbound outside git)")
            elif cur is None:
                problems.append(f"{rid}: repo state unavailable, cannot confirm PASS is current")
            elif r["state"] != cur:
                problems.append(f"{rid}: STALE (recorded {r['state']}, current {cur}); re-run")
            recorded = r.get("inputs", {})
            if not isinstance(recorded, dict) or any(
                not name or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                for name, digest in recorded.items()
            ):
                problems.append(f"{rid}: malformed input fingerprints")
                continue
            if recorded:
                try:
                    base = input_directory(repo, r.get("cwd"), recorded)
                    current = input_hashes(base, recorded, ev_path)
                    for name in recorded:
                        bound.add((rid, _norm(os.path.join(base, name))))
                        if recorded[name] != current[name]:
                            problems.append(f"{rid}: STALE input {name!r}; re-run")
                except ValueError as err:
                    problems.append(f"{rid}: STALE input; {err}")
    required = [item for group in a.require for item in group.split(",")]
    for rid, name in a.require_input:
        required.append(rid)
        path = os.path.join(repo, name)
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode) or (rid, _norm(path)) not in bound:
                problems.append(f"{rid}: missing required input {name!r}")
        except (OSError, ValueError) as err:
            problems.append(f"{rid}: unavailable required input {name!r}: {err}")
    for rid in dict.fromkeys(required):
        if not rid.strip():
            problems.append("--require needs a nonempty ID in every position")
            continue
        r = seen.get(rid)
        if r is None:
            problems.append(f"{rid}: required check has no record (NOT_RUN)")
        elif r.get("status") != "PASS":
            problems.append(f"{rid}: required check is {r.get('status')}")
    if problems:
        print("ewk check: FAIL")
        for p in problems:
            print("  - " + p)
        return 1
    n = sum(1 for r in data["records"] if isinstance(r, dict) and r.get("status") == "PASS")
    print(f"ewk check: OK ({n} PASS, {len(data['records'])} records, state {cur or 'unbound'})")
    return 0


# ---------------------------------------------------------------------- guard
SECRET_RES = [
    ("private key block", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
    ("AWS access key id", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("Slack token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("generic sk- key", re.compile(r"\bsk-[A-Za-z0-9]{32,}")),
]
TEXT_EXTS = {".md", ".txt", ".py", ".ps1", ".sh", ".cs", ".xaml", ".json", ".toml",
             ".yml", ".yaml", ".js", ".jsx", ".ts", ".tsx", ".css", ".html", ".csv", ".rs", ".go",
             ".tex", ".bib", ".lean"}
NO_BOM_EXTS = {".py", ".sh", ".json", ".toml", ".yml", ".yaml", ".cs", ".xaml", ".js", ".ts", ".jsx", ".tsx",
               ".lean", ".tex", ".bib"}
DEFAULT_BASES = ["upstream/dev", "origin/dev", "upstream/main", "origin/main", "main", "master"]
DEFAULT_INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
INSTRUCTION_FILENAMES = {
    "agents.md", "agents.override.md", "claude.md", "gemini.md",
    "skill.md", ".cursorrules", "copilot-instructions.md",
}
PS1_NATIVE_CALL_RE = re.compile(r"&\s+\$[A-Za-z_]")
PS1_STOP_PREF_RE = re.compile(r"\$ErrorActionPreference\s*=\s*['\"]Stop['\"]", re.IGNORECASE)
PS1_CONT_PREF_RE = re.compile(
    r"\$ErrorActionPreference\s*=\s*['\"](?:Continue|SilentlyContinue)['\"]",
    re.IGNORECASE,
)
PS1_RESET_EXIT_RE = re.compile(
    r"(?:^|[;{])[ \t]*\$(?:global:)?LASTEXITCODE\s*=\s*0[ \t]*(?=[;#}\r\n]|$)", re.I | re.M)
PS1_FAILOPEN_NULL_EXIT_RE = re.compile(
    r"(?:\$null\s*-eq\s*\$(?:global:)?LASTEXITCODE|\$(?:global:)?LASTEXITCODE\s*-eq\s*\$null)"
    r"[^\r\n{}]*\{(?:[^{}]{0,160}(?:=\s*0\b|(?:exit|return)\s+0\b)|\s*0\s*\})",
    re.IGNORECASE,
)


def is_agent_instruction_path(rel):
    parts = [p.casefold() for p in rel.replace("\\", "/").split("/") if p]
    if not parts:
        return False
    name = parts[-1]
    parents = set(parts[:-1])
    return (name in INSTRUCTION_FILENAMES
            or (".github" in parents and "instructions" in parents)
            or (".cursor" in parents and "rules" in parents))


def _lines(b):
    return b.decode("utf-8", "replace").splitlines()


def _ps1_code(text):
    no_blocks = re.sub(r"<#.*?#>", "", text, flags=re.DOTALL)
    return "\n".join(line for line in no_blocks.splitlines() if not line.lstrip().startswith("#"))


def _missing_reset(code):
    start = 0
    for call in PS1_NATIVE_CALL_RE.finditer(code):
        if not PS1_RESET_EXIT_RE.search(code, start, call.start()):
            return True
        start = call.end()
    return False


def _valid_rel_paths(paths):
    if not isinstance(paths, list):
        return False
    for path in paths:
        if (not isinstance(path, str) or not path.strip()
                or os.path.isabs(path) or re.match(r"^[A-Za-z]:", path)):
            return False
        parts = path.replace("\\", "/").split("/")
        if any(part in ("", ".", "..") for part in parts):
            return False
    return True


def cmd_guard(a):
    repo = os.path.abspath(a.repo)
    top = git(repo, "rev-parse", "--show-toplevel")
    if top is None or top.returncode != 0:
        print("ewk guard: not a git repository; cannot determine changes (not a pass)")
        return 2
    root = os.fsdecode(top.stdout.removesuffix(b"\n"))
    conf = {}
    cpath = os.path.join(root, ".ewk.json")
    if os.path.exists(cpath):
        try:
            with open(cpath, "r", encoding="utf-8") as f:
                conf = json.load(f)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            print(f"ewk guard: bad .ewk.json: {e}")
            return 2
    if not isinstance(conf, dict):
        print("ewk guard: bad .ewk.json: expected a JSON object")
        return 2
    protected = conf.get("protected_paths", [])
    local_re = conf.get("local_path_re", "")
    bases = conf.get("bases", [])
    if not all(isinstance(group, list) and all(isinstance(v, str) and v.strip() for v in group)
               for group in (protected, bases)) or not isinstance(local_re, str):
        print("ewk guard: invalid protected_paths, bases or local_path_re")
        return 2
    try:
        re.compile(local_re, re.I)
    except re.error as err:
        print(f"ewk guard: invalid local_path_re: {err}")
        return 2
    bases += DEFAULT_BASES
    max_instruction_bytes = a.max_instruction_bytes
    if max_instruction_bytes is None and "max_instruction_bytes" in conf:
        max_instruction_bytes = conf["max_instruction_bytes"]
    if max_instruction_bytes is not None:
        if type(max_instruction_bytes) is not int or max_instruction_bytes <= 0:
            print("ewk guard: max_instruction_bytes must be a positive integer")
            return 2
    instruction_files = conf.get("instruction_files", list(DEFAULT_INSTRUCTION_FILES))
    if not _valid_rel_paths(instruction_files):
        print("ewk guard: instruction_files must be a list of clean relative paths")
        return 2
    instruction_files = [path.replace("\\", "/") for path in instruction_files]
    strict_inventory = conf.get("strict_instruction_inventory", False)
    if type(strict_inventory) is not bool:
        print("ewk guard: strict_instruction_inventory must be a boolean")
        return 2
    strict_inventory |= a.strict_instruction_inventory

    def ok_ref(ref):
        r = git(root, "rev-parse", "--verify", "-q", ref + "^{commit}")
        return r is not None and r.returncode == 0

    base = None
    if not a.worktree_only:
        if a.base:
            if not ok_ref(a.base):
                print(f"ewk guard: cannot resolve base '{a.base}' (not a pass; fetch it first)")
                return 2
            base = a.base
        else:
            base = next((b for b in bases if ok_ref(b)), None)
            if base is None:
                print("ewk guard: no base ref found; pass --base or --worktree-only (not a pass)")
                return 2

    targets = [f"{base}...HEAD", "HEAD"] if base else ["HEAD"]
    calls = []
    flags = ("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames")
    for target in targets:
        calls.extend([(*flags, "--name-only", "-z", target, "--"), (*flags, "-U0", target, "--")])
    calls.append(("ls-files", "--others", "--exclude-standard", "-z"))
    if strict_inventory:
        calls.append(("ls-files", "--cached", "-z"))
    results = _git_parallel(root, calls)
    for args, result in zip(calls, results):
        if result is None or result.returncode:
            print(f"ewk guard: could not read changes (git {' '.join(args)}); not a pass")
            return 2

    def names(result):
        return {os.fsdecode(x) for x in result.stdout.split(b"\0") if x}

    repo_files = None
    tracked = names(results.pop()) if strict_inventory else set()
    untracked = names(results.pop())
    if strict_inventory:
        listed = set(instruction_files)
        repo_files = {p for p in tracked | untracked if (p in listed or is_agent_instruction_path(p))
                      and os.path.isfile(os.path.join(root, p))}
    files = untracked.union(*(names(r) for r in results[::2]))
    patch = (line for r in results[1::2] for line in _lines(r.stdout))
    added, in_hunk = [], False
    for l in patch:
        if l.startswith("diff --git"):
            in_hunk = False
        elif l.startswith("@@"):
            in_hunk = True
        elif in_hunk and l.startswith("+"):
            added.append(l[1:])
    for rel in sorted(untracked):
        try:
            with open(os.path.join(root, rel), "rb") as f:
                blob = f.read()
        except OSError:
            continue
        if b"\0" not in blob:
            added += _lines(blob)

    def worktree_blob(rel):
        full = os.path.join(root, rel)
        if not os.path.isfile(full):
            return None
        with open(full, "rb") as f:
            return f.read()

    base_ref = base or "HEAD"

    def base_blob(rel):
        r = git(root, "show", f"{base_ref}:{rel.replace(os.sep, '/')}")
        return r.stdout if (r is not None and r.returncode == 0) else None

    fails = guard_findings(
        files,
        added,
        protected,
        local_re,
        worktree_blob,
        max_instruction_bytes=max_instruction_bytes,
        instruction_files=instruction_files if "instruction_files" in conf else None,
        strict_instruction_inventory=strict_inventory,
        repo_files=repo_files,
        read_base_blob=base_blob,
    )
    if fails:
        for what, fix in fails:
            print(f"FAIL: {what}\n  fix: {fix}")
        return 1
    print(f"ewk guard: OK ({len(files)} changed files, base {base or 'worktree-only'})")
    return 0


def guard_findings(files, added, protected, local_re, read_blob,
                   max_instruction_bytes=None, instruction_files=None,
                   strict_instruction_inventory=False, repo_files=None, read_base_blob=None):
    """Apply the same content rules to worktree files or committed Git blobs."""
    fails = []

    def bad(what, fix):
        fails.append((what, fix))

    for p in protected:
        hit = sorted(f for f in files if f.replace("\\", "/").startswith(p))
        if hit:
            bad(f"change touches protected path '{p}': {hit[0]}",
                "revert these files or get explicit user authorization")
    for rel in sorted(files):
        blob = read_blob(rel)
        if blob is None:
            continue
        ext = os.path.splitext(rel)[1].lower()
        if ext in TEXT_EXTS and blob.startswith((b"\xff\xfe", b"\xfe\xff", b"\0\0\xfe\xff")):
            bad(f"{rel} has a UTF-16/32 BOM", "save as UTF-8 with an explicit output encoding")
            continue
        if b"\0" in blob:
            if ext in TEXT_EXTS:
                bad(f"{rel} contains NUL bytes", "save text as UTF-8 without embedded NULs")
            continue
        if ext == ".sh" and b"\r" in blob:
            bad(f"{rel} contains CRLF or bare CR", "use LF line endings for POSIX shells")
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError:
            if ext in TEXT_EXTS:
                bad(f"{rel} is not valid UTF-8", "re-save as UTF-8 (with BOM for .ps1 containing non-ASCII)")
            continue
        if "\ufffd" in text:
            bad(f"{rel} contains U+FFFD replacement characters (mojibake)",
                "restore the damaged lines from the previous revision and re-edit with an encoding-safe tool")
        if ext in NO_BOM_EXTS and blob.startswith(b"\xef\xbb\xbf"):
            prev = read_base_blob(rel) if read_base_blob is not None else None
            if not (prev is not None and prev.startswith(b"\xef\xbb\xbf")):
                bad(f"{rel} introduces a UTF-8 BOM in a code/config file",
                    "save as UTF-8 without BOM (BOM is only required for non-ASCII .ps1 files)")
        if ext == ".ps1":
            if any(ord(c) > 127 for c in text) and not blob.startswith(b"\xef\xbb\xbf"):
                bad(f"{rel} has non-ASCII text but no UTF-8 BOM (Windows PowerShell 5.1 misreads it)",
                    "save as UTF-8 with BOM, or make it ASCII-only")
            if b"\r\n" in blob and b"\n" in blob.replace(b"\r\n", b""):
                bad(f"{rel} mixes CRLF and LF line endings",
                    "normalize line endings consistently across the .ps1 file (CRLF or LF)")
            ps1_code = _ps1_code(text)
            if "lastexitcode" in ps1_code.lower():
                if PS1_NATIVE_CALL_RE.search(ps1_code):
                    if (PS1_STOP_PREF_RE.search(ps1_code)
                            and not PS1_CONT_PREF_RE.search(ps1_code)):
                        bad(f"{rel} sets $ErrorActionPreference='Stop' around native command '& $...' without scoping 'Continue' (breaks PS 5.1 stderr/exit-code handling)",
                            "temporarily set $ErrorActionPreference = 'Continue' around native commands and restore it in a finally block")
                    if _missing_reset(ps1_code):
                        bad(f"{rel} invokes native '& $...' and reads $LASTEXITCODE without resetting $global:LASTEXITCODE = 0 first",
                            "set $global:LASTEXITCODE = 0 before invoking the native command so stale exit codes cannot leak")
                if PS1_FAILOPEN_NULL_EXIT_RE.search(ps1_code):
                    bad(f"{rel} maps $null $LASTEXITCODE to 0 (fail-open exit code)",
                        "fail closed with a non-zero exit code when $LASTEXITCODE is $null")
    for line in added:
        for name, rx in SECRET_RES:
            if rx.search(line):
                bad(f"added line looks like a secret ({name})",
                    "remove it, rotate the credential if it was real, load it from the environment instead")
                break
    if local_re:
        rx = re.compile(local_re, re.I)
        for line in added:
            if rx.search(line):
                bad("added line contains a local path/identity matching local_path_re",
                    "use a relative path or configuration; keep local paths out of the repository")
                break
    explicit = instruction_files is not None
    if not explicit:
        instruction_files = DEFAULT_INSTRUCTION_FILES
    if max_instruction_bytes is not None:
        for rel in instruction_files:
            blob = read_blob(rel)
            if blob is not None:
                size = len(blob.replace(b"\r\n", b"\n"))
                if size > max_instruction_bytes:
                    bad(f"{rel} is {size} bytes (exceeds max_instruction_bytes={max_instruction_bytes})",
                        "keep root instructions lean; move enforceable checks into scripts/tests and details into on-demand references")
    if strict_instruction_inventory:
        if repo_files is None:
            bad("strict_instruction_inventory requested without repository file inventory",
                "provide full repository file inventory to guard_findings")
        else:
            reviewed = {path.replace("\\", "/") for path in instruction_files}
            discovered = {path.replace("\\", "/") for path in repo_files if is_agent_instruction_path(path)}
            if explicit and reviewed - repo_files:
                bad(f"strict_instruction_inventory: missing files: {', '.join(sorted(reviewed - repo_files))}",
                    "restore the listed files or review the inventory change")
            unreviewed = sorted(discovered - reviewed)
            if unreviewed:
                bad(f"strict_instruction_inventory: unreviewed agent instruction files outside instruction_files: {', '.join(unreviewed)}",
                    "remove/archive redundant instruction files or explicitly add reviewed entries to instruction_files in .ewk.json")
    return fails


# ---------------------------------------------------------------------- route
CRITICAL_PATH = [
    (re.compile(r"(^|/)migrations?/", re.I), "data migration path"),
    (re.compile(r"(^|/)\.github/workflows/", re.I), "CI/release automation"),
    (re.compile(r"(^|/)(auth|security|crypto|secrets?)[^/]*", re.I), "auth/security/secret code"),
    (re.compile(r"(^|/)[^/]*(deploy|release|publish)[^/]*\.(sh|ps1|py|ya?ml)$", re.I), "deploy/release script"),
    (re.compile(r"\.sql$", re.I), "SQL / schema"),
]
STANDARD_PATH = [
    (re.compile(r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|Cargo\.lock|requirements[^/]*\.txt|[^/]+\.csproj|go\.sum)$", re.I),
     "dependency manifest (check license/audit)"),
]
DOC_EXT = {".md", ".txt", ".rst"}
DOC_ASSET_EXT = {".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"}
FLAGS = ["irreversible", "concurrency", "data_migration", "security", "public_release", "perf_critical"]
TASK_TYPES = ("bug", "feature", "perf", "ui", "concurrency", "release", "research")
TASK_METHODS = {
    ("research", "Fast"): ["research-engineering"],
    ("research", "Standard"): ["research-engineering"],
    ("research", "Critical"): ["research-engineering", "interrogate-evidence"],
    ("bug", "Critical"): ["interrogate-evidence"],
    ("feature", "Critical"): ["architect-options", "blast-radius-proof", "interrogate-evidence"],
    ("perf", "Fast"): ["benchmark-checklist"],
    ("perf", "Standard"): ["benchmark-checklist", "hillclimb"],
    ("perf", "Critical"): ["benchmark-checklist", "hillclimb", "interrogate-evidence"],
    ("ui", "Standard"): ["project-local-verification"],
    ("ui", "Critical"): ["project-local-verification", "visual-parity", "interrogate-evidence"],
    ("concurrency", "Standard"): ["property-concurrency-tests"],
    ("concurrency", "Critical"): ["formal-verification-contract", "interrogate-evidence"],
    ("release", "Standard"): ["isolated-home-verify"],
    ("release", "Critical"): ["isolated-worktree-integrate", "rollback-drill", "interrogate-evidence"],
}


def cmd_route(a):
    if a.files_from == "-":
        paths = [l.strip() for l in sys.stdin.read().splitlines() if l.strip()]
    elif a.files_from:
        with open(a.files_from, "r", encoding="utf-8") as f:
            paths = [l.strip() for l in f if l.strip()]
    else:
        paths = []
    norm = [p.replace("\\", "/") for p in paths]
    reasons, tier = [], "Fast"
    crit = [(p, why) for p in norm for rx, why in CRITICAL_PATH if rx.search(p)]
    for f in FLAGS:
        if getattr(a, f):
            reasons.append(f"flag --{f.replace('_', '-')}")
            tier = "Critical"
    if crit:
        tier = "Critical"
        reasons += [f"{why}: {p}" for p, why in crit[:3]]
    if tier != "Critical":
        if not norm:
            tier = "Standard"
            reasons.append("no change set provided; classify manually")
        else:
            non_doc = []
            for path in norm:
                ext = os.path.splitext(path)[1].lower()
                if ext not in DOC_EXT and not (path.startswith("docs/") and ext in DOC_ASSET_EXT):
                    non_doc.append(path)
            if non_doc:
                tier = "Standard"
                reasons.append(f"code or config changed ({len(non_doc)} files); "
                               "a low-risk local fix may run Fast with the reason recorded")
            std = [(p, why) for p in norm for rx, why in STANDARD_PATH if rx.search(p)]
            if std:
                tier = "Standard"
            reasons += [f"{why}: {p}" for p, why in std[:2]]
    task_type = getattr(a, "task_type", "") or ""
    if task_type in ("concurrency", "release") and tier == "Fast":
        tier = "Standard"
        reasons.append(f"task-type {task_type} prohibits Fast tier")
    if tier == "Fast" and not reasons:
        reasons.append("docs-only change, no risk flags")
    out = {"tier": tier, "reasons": reasons, "advisory": True,
           "note": "escalate on new risk; downgrading needs a stated reason"}
    if task_type:
        out["task_type"] = task_type
        out["recommended_methods"] = TASK_METHODS.get((task_type, tier), [])
    print(json.dumps(out, ensure_ascii=False))
    return 0


# ----------------------------------------------------------------------- main
def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # same bytes on every console
    ap = argparse.ArgumentParser(prog="ewk", description=__doc__.split("\n")[0])
    sp = ap.add_subparsers(dest="sub", required=True)
    r = sp.add_parser("run", help="run a command, record bound evidence")
    r.add_argument("--evidence", required=True)
    r.add_argument("--id", required=True)
    r.add_argument("--repo", default=".")
    r.add_argument("--timeout", type=float, default=600)
    r.add_argument("--note", default="")
    r.add_argument("--input", action="append", default=[], metavar="FILE",
                   help="bind a verification input file by SHA-256 (repeatable, relative to --repo)")
    r.add_argument("cmd", nargs=argparse.REMAINDER)
    c = sp.add_parser("check", help="validate evidence against current state")
    c.add_argument("--evidence", required=True)
    c.add_argument("--repo", default=".")
    c.add_argument("--require-input", action="append", nargs=2, default=[], metavar=("ID", "FILE"),
                   help="require a PASS that fingerprinted FILE (relative to --repo, repeatable)")
    c.add_argument("--require", action="append", default=[], help="required PASS IDs, comma-separated or repeated")
    c.add_argument("--allow-unbound", action="store_true", help="accept PASS records with no git state (non-git dirs)")
    g = sp.add_parser("guard", help="mechanical diff checks")
    g.add_argument("--repo", default=".")
    g.add_argument("--base", default="")
    g.add_argument("--worktree-only", action="store_true")
    g.add_argument("--max-instruction-bytes", type=int, default=None,
                   help="optional max byte budget for root instruction files (overrides .ewk.json)")
    g.add_argument("--strict-instruction-inventory", action="store_true",
                   help="fail if any tracked/untracked agent instruction file exists outside instruction_files")
    t = sp.add_parser("route", help="advisory risk tier")
    t.add_argument("--files-from", default="", help="file with one changed path per line, or - for stdin")
    t.add_argument("--task-type", choices=TASK_TYPES, default="",
                   help="optional task type for on-demand specialized method routing")
    for f in FLAGS:
        t.add_argument("--" + f.replace("_", "-"), dest=f, action="store_true")
    a = ap.parse_args(argv)
    if a.sub == "run" and a.cmd and a.cmd[0] == "--":
        a.cmd = a.cmd[1:]
    return {"run": cmd_run, "check": cmd_check, "guard": cmd_guard, "route": cmd_route}[a.sub](a)


if __name__ == "__main__":
    sys.exit(main())
