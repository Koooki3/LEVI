"""Writes ``levi/marvel0/aeri_prompts.json``: the words and the key tables of
terminal D (``levi/automatic/console_text.py``, ``console.py``) for each AERI
code version the page knows (a "profile"), copied from the real sources with
``git show`` and the ``ast`` module (nothing of AERI is imported or run).

    uv run --no-sync python tests/marvel0/regen_aeri_prompts.py [--check]

``--check`` only compares what this would write with the committed file.
The page reads the JSON (``levi/marvel0/aeri_screen.py``): it tells terminal D's
prompts apart by these templates. ``scripts/check_aeri_prompts.py`` checks a
worktree against the same file; ``tests/marvel0/fake_aeri.py`` prints these
templates. So a word that D changes is found in one place, and a profile
that differs from the code it names cannot be hosted (the page refuses an
unknown version rather than guessing).

The profiles (decision 2026-10-21): ``harvest-5bc750ca`` is the default, the
code of the real run of 18 Oct (``r08``); ``bfdee2cf`` is the reviewed pin of
AERI.md (it has no startup home, no forward progress line, no reverse ``m``
hint); ``main-297a74c3`` is main's AERI code (harvest plus the ``camera_stale``
wait and the early-check pause line); ``main-ab38c7b1`` is main's AERI code with
the reverse reset policy and the bounded takeover ``GRASP_ASSIST`` (it is the
only one whose profile carries the ``grasp_assist`` capability, the takeover's
key table ``assist_keys`` and ``grasp_assist.py`` among the pinned sources);
``main-e72962fa`` is the guard-relaxation merge of main (same capabilities as
``main-ab38c7b1``, plus the ``action_refused`` wait and the held waits). The
older profiles stay in the table so an old pin remains usable for a rollback.
``main-4b93fb34`` adds automatic grasp and unattended rounds, pinning their
locator, final hand-back and physical admission sources as well as the prompts.
``main-d5645c55`` (2026-11-20) re-grasps at the forward policy's release pose and
verifies the first reset command; same capabilities as ``main-4b93fb34``.
``main-b93e22ad`` (2026-11-20) settles the release heading with tracking slack
and falls back to the camera when the release pose is not reached.
``main-5ea0b542`` (2026-11-20) judges the release pose during the descent only
once the tool settled."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_aeri_prompts import assignments

OUT = ROOT / "levi" / "marvel0" / "aeri_prompts.json"
# The maintainer's checkout (it holds lab/worktrees/); elsewhere, such as on CI,
# this repository itself: the profiles' worktrees are then absent and the tests
# that need them skip, but importing this module must not fail.
LAB = next(
    (p for p in Path(__file__).resolve().parents if (p / "lab" / "worktrees").is_dir()),
    ROOT,
)
PROFILES = {
    "harvest-5bc750ca": {
        "repo": LAB / "lab" / "worktrees" / "harvest-validation-fix",
        "commit": "5bc750ca",
        "title": "The code of the real run of 18 Oct (harvest-validation-fix)",
    },
    "bfdee2cf": {
        "repo": LAB / "lab" / "worktrees" / "aeri-subtask-loop",
        "commit": "bfdee2cf",
        "title": "The reviewed pin of AERI.md (aeri-subtask-loop)",
    },
    "main-297a74c3": {
        "repo": LAB,
        "commit": "297a74c3",
        "title": "main's AERI code (297a74c3)",
    },
    "main-ab38c7b1": {
        "repo": LAB,
        "commit": "ab38c7b1",
        "title": "main's AERI code with the reset policy and the takeover (ab38c7b1)",
    },
    "main-e72962fa": {
        "repo": LAB,
        "commit": "e72962fa",
        "title": "main's AERI code (e72962fa): guard relaxation, held waits",
    },
    "main-4b93fb34": {
        "repo": LAB,
        "commit": "4b93fb34b5a79832ff30acc1db61dc54ef36836d",
        "title": "AERI code (4b93fb34): automatic grasp and unattended runs",
    },
    "main-d5645c55": {
        "repo": LAB,
        "commit": "d5645c55d65225243ade7a547e83b6cd2d8f714b",
        "title": "AERI code (d5645c55): re-grasp at the release pose, verified first reset command",
    },
    "main-b93e22ad": {
        "repo": LAB,
        "commit": "b93e22adb959723d5fb1fee04fe31fdf50aa4bcb",
        "title": "AERI code (b93e22ad): release heading settles with tracking slack, camera fallback",
    },
    "main-5ea0b542": {
        "repo": LAB,
        "commit": "5ea0b5426a874e647e90d2201d087796b1a87c37",
        "title": "AERI code (5ea0b542): release pose judged once the tool settled",
    },
}
SOURCES = (
    "levi/automatic/console_text.py",
    "levi/automatic/console.py",
    "levi/automatic/subtask_units.py",
    "levi/automatic/fr3_run.py",
)
# Sources only a profile with the ``grasp_assist`` capability pins: the takeover's
# key table lives in ``grasp_assist.py`` (the console imports it), so a change of a
# key letter changes that file's digest and the page refuses the code.
SOURCES_GRASP_ASSIST = ("levi/automatic/grasp_assist.py",)
# Only the automatic-capable profile pins the locator, final hand-back and
# physical admission gate; historical profiles retain their original digests.
SOURCES_AUTO_GRASP = (
    "levi/automatic/auto_grasp.py",
    "levi/automatic/orchestrator.py",
    "levi/automatic/fr3_assist.py",
)
# Words D never prints during a hosted subtask run (provider scene questions,
# the label card, the old human-assisted path).
SKIP_PREFIXES = ("scene_", "label_", "legacy_", "target_", "plain_", "v_")
# Literal tables of console.py the page needs.
TABLES = (
    "ENTER",
    "QUIT",
    "VERDICT_KEYS",
    "CONFIRM_KEYS",
    "CANCEL_KEYS",
    "WAIT_REASONS",
    "SUBTASK_WAIT_NOTES",
    "CONFIRM_REASONS",
    "ROUTINE_WAITS",
)
# The wait reasons whose Enter cannot resume (the text asks to end the run). The
# takeover's abort is one: the gate stays closed and Enter is refused.
NO_RESUME = ("startup_home_not_executed", "grasp_assist_aborted")
# The prompt texts that ask the person to put the scene or the arm right first.
RESTORE_TODOS = (
    "todo_reset_enter",
    "todo_reset_resume",
    "todo_home_resume",
    "todo_home_pose_resume",
    "todo_subtask_restart",
    "todo_subtask_restart_confirm",
)
RESTORE_PHASES = ("sub_wait_forward", "sub_wait_after_forward", "sub_wait_reverse")
# Lines of other programs terminal D's output holds (r08's recording): they do
# not close a prompt and they are not read as state.
FOREIGN = [
    r"^\s*server config: ",
    r"^\s*NOTE: ",
    r"^Homing over \d+ steps",
    r"^Home reached\.",
    r"^Home verified: ",
    r"^Gripper reply confirmed: ",
    r"^warning: ",
    r"^hostchild: ",
    r"^={20,}$",
    r"^-{20,}$",
    r"^Traceback \(most recent call last\)",
    r'^\s+File "',
]
# Source snippets the drift check looks for (file, substring): the key tables
# and the order of the prompts' own code.
CODE = (
    ("levi/automatic/console.py", 'ENTER = ("\\n", "\\r")'),
    ("levi/automatic/console.py", 'QUIT = ("q", "Q", "\\x04")'),
    (
        "levi/automatic/console.py",
        'VERDICT_KEYS = {"s": "success", "f": "failure", "d": "discard"}',
    ),
    ("levi/automatic/console.py", 'CONFIRM_KEYS = ("y", "Y")'),
    ("levi/automatic/console.py", 'CANCEL_KEYS = ("n", "N")'),
    (
        "levi/automatic/console.py",
        "self.keys.flush()  # a stale Enter must not release a round",
    ),
    ("levi/automatic/fr3_run.py", 'phrase = "execute " + job["config"].run_id'),
    ("levi/automatic/fr3_run.py", 'phrase += " after policy switch check"'),
    ("levi/automatic/fr3_run.py", "if not sys.stdin.isatty():"),
)
# What the takeover's key table is made of (``grasp_assist.KEY_CHARS``).
CODE_GRASP_ASSIST = (
    ("levi/automatic/grasp_assist.py", "KEY_CHARS = {"),
    ("levi/automatic/console.py", "if key in ga.KEY_CHARS:"),
)
CODE_START_HOME = (
    ("levi/automatic/console.py", '("object_handled", "o")'),
    ("levi/automatic/console.py", '("path_clear", "p")'),
    ("levi/automatic/console.py", '("gripper_will_open", "h")'),
)
# ``reset_policy``: the code has the job keys ``subtask.reverse_policy_role`` and
# ``subtask.reset_prompts`` (the reverse loop on the reset policy service, the
# step-5 prepare form's ``reset_policy``). ``grasp_assist``: the code has the job
# key ``subtask.grasp_assist`` and the takeover's prompts and keys (the form's
# ``grasp_assist`` and the page's takeover buttons). A version without the
# capability is refused the form key and is never offered a takeover button; only
# a profile of a commit that has the code may say true.
CAPABILITIES = {
    "harvest-5bc750ca": {
        "start_home": True,
        "progress_line": True,
        "reverse_m": True,
        "camera_stale": False,
        "early_check": False,
        "reset_policy": False,
        "grasp_assist": False,
    },
    "bfdee2cf": {
        "start_home": False,
        "progress_line": False,
        "reverse_m": False,
        "camera_stale": False,
        "early_check": False,
        "reset_policy": False,
        "grasp_assist": False,
    },
    "main-297a74c3": {
        "start_home": True,
        "progress_line": True,
        "reverse_m": True,
        "camera_stale": True,
        "early_check": True,
        "reset_policy": False,
        "grasp_assist": False,
    },
    "main-ab38c7b1": {
        "start_home": True,
        "progress_line": True,
        "reverse_m": True,
        "camera_stale": True,
        "early_check": True,
        "reset_policy": True,
        "grasp_assist": True,
    },
    "main-e72962fa": {
        "start_home": True,
        "progress_line": True,
        "reverse_m": True,
        "camera_stale": True,
        "early_check": True,
        "reset_policy": True,
        "grasp_assist": True,
    },
    "main-4b93fb34": {
        "start_home": True,
        "progress_line": True,
        "reverse_m": True,
        "camera_stale": True,
        "early_check": True,
        "reset_policy": True,
        "grasp_assist": True,
        "auto_grasp": True,
    },
    "main-d5645c55": {
        "start_home": True,
        "progress_line": True,
        "reverse_m": True,
        "camera_stale": True,
        "early_check": True,
        "reset_policy": True,
        "grasp_assist": True,
        "auto_grasp": True,
    },
    "main-b93e22ad": {
        "start_home": True,
        "progress_line": True,
        "reverse_m": True,
        "camera_stale": True,
        "early_check": True,
        "reset_policy": True,
        "grasp_assist": True,
        "auto_grasp": True,
    },
    "main-5ea0b542": {
        "start_home": True,
        "progress_line": True,
        "reverse_m": True,
        "camera_stale": True,
        "early_check": True,
        "reset_policy": True,
        "grasp_assist": True,
        "auto_grasp": True,
    },
}


def show(repo: Path, commit: str, path: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "show", f"{commit}:{path}"],
        capture_output=True,
        check=True,
    )
    return done.stdout.decode("utf-8")


def profile(name: str, spec: dict) -> dict:
    repo, commit = spec["repo"], spec["commit"]
    caps = CAPABILITIES[name]
    paths = (
        SOURCES
        + (SOURCES_GRASP_ASSIST if caps["grasp_assist"] else ())
        + (SOURCES_AUTO_GRASP if caps.get("auto_grasp") else ())
    )
    sources = {path: show(repo, commit, path) for path in paths}
    text = assignments(sources[SOURCES[0]], {"TEXT"})["TEXT"]
    tables = assignments(sources[SOURCES[1]], set(TABLES))
    missing = [t for t in TABLES if t not in tables]
    if missing:
        raise SystemExit(f"{name}: console.py has no table {missing}")
    texts = {
        lang: {k: v for k, v in table.items() if not k.startswith(SKIP_PREFIXES)}
        for lang, table in text.items()
    }
    code = [{"file": f, "source": s} for f, s in CODE]
    if caps["start_home"]:
        code += [{"file": f, "source": s} for f, s in CODE_START_HOME]
    if caps["grasp_assist"]:
        code += [{"file": f, "source": s} for f, s in CODE_GRASP_ASSIST]
    for entry in code:
        if entry["source"] not in sources[entry["file"]]:
            raise SystemExit(f"{name}: {entry['source']!r} is not in {entry['file']}")
    wait_reasons = tables["WAIT_REASONS"]
    extra = {}
    if caps["grasp_assist"]:
        # the takeover's key letters (the bytes the page may type), as the code
        # writes them: letter -> key name
        assist = assignments(sources[SOURCES_GRASP_ASSIST[0]], {"KEY_CHARS"})
        if "KEY_CHARS" not in assist:
            raise SystemExit(f"{name}: grasp_assist.py has no KEY_CHARS")
        extra["assist_keys"] = assist["KEY_CHARS"]
    return {
        **extra,
        "title": spec["title"],
        "commit": commit,
        "capabilities": caps,
        "keys": {
            "enter": list(tables["ENTER"]),
            "quit": list(tables["QUIT"]),
            "verdict": tables["VERDICT_KEYS"],
            "confirm": list(tables["CONFIRM_KEYS"]),
            "cancel": list(tables["CANCEL_KEYS"]),
        },
        "wait_reasons": {k: list(v) for k, v in sorted(wait_reasons.items())},
        "wait_notes": tables["SUBTASK_WAIT_NOTES"],
        "confirm_reasons": tables["CONFIRM_REASONS"],
        "routine_waits": tables["ROUTINE_WAITS"],
        "no_resume_reasons": [r for r in NO_RESUME if r in wait_reasons],
        "restore_todos": list(RESTORE_TODOS),
        "restore_phases": list(RESTORE_PHASES),
        "texts": texts,
        "code": code,
        "sources_sha256": {
            path: hashlib.sha256(body.encode()).hexdigest()
            for path, body in sources.items()
        },
    }


def build() -> dict:
    return {
        "schema": "levi.marvel0.aeri_prompts.v1",
        "about": (
            "Terminal D's words and key tables per AERI code version, copied "
            "from the sources by tests/marvel0/regen_aeri_prompts.py; checked "
            "against a worktree by scripts/check_aeri_prompts.py."
        ),
        "default": "harvest-5bc750ca",
        "foreign": FOREIGN,
        "profiles": {name: profile(name, spec) for name, spec in PROFILES.items()},
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    text = json.dumps(build(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if args.check:
        same = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        print("same" if same else f"differs: run this script without --check ({OUT})")
        return 0 if same else 1
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT} ({len(text)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
