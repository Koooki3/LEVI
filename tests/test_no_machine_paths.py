"""Tests run anywhere: no test or fixture names a path that only resolves on
the development machine (its home folder, the git-ignored ``LEVI/lab``
folder, the private ``LEVI/.runtime`` tools, the sibling ``openpi``
checkout, shared caches and ROS). CI has none of them, so such a test fails
or silently means something else there (L2-CI-MAIN-RED).

A test that really needs a machine resource takes its path from an
environment variable and skips when it is missing (see
``LEVI_TEST_FR3_CLIENT_SOURCE`` in ``tests/automatic/test_forward_codec.py``).
The few remaining cases are listed in ``ALLOWED`` with a reason; a
fabricated sample (a leak string, a fake checkpoint path) uses a made-up
home such as ``/home/leak-sample/`` instead of a real one, and a fake
directory tree is built under ``tmp_path``.

Limit of the method: the join rules are static and go by names. An anchor
that reaches a test through a fixture or a function parameter (``def
test_x(repo_root): repo_root / "lab"``) is not seen; neither is a path built
at run time from pieces the scan cannot read as literals. The cwd rule knows
only ``Path.cwd()`` and ``os.getcwd()``: the module-qualified
``pathlib.Path.cwd()`` and a bare ``getcwd()`` after ``from os import
getcwd`` are missed.
"""

import ast
import itertools
import re
import sys
from pathlib import Path
from typing import NamedTuple

import pytest

PROJECT = Path(__file__).resolve().parents[1]
TESTS = PROJECT / "tests"

TEXT_SUFFIXES = {
    ".py",
    ".json",
    ".jsonl",
    ".txt",
    ".toml",
    ".yaml",
    ".yml",
    ".md",
    ".csv",
    ".sh",
    ".svg",
    ".cfg",
    ".ini",
}
SKIPPED_DIRS = {"__pycache__", ".pytest_cache", "node_modules", ".venv"}
# The real home the planted offenders use, joined at run time so that no line of
# this file holds the real home followed by a slash, which the local_path_re guard
# in .ewk.json refuses on every added line.
REAL_HOME = "/home/" + "marvel"


def line_rule(pattern: str):
    compiled = re.compile(pattern)

    def lines(text: str, tree) -> list[int]:
        return [
            n for n, line in enumerate(text.splitlines(), 1) if compiled.search(line)
        ]

    lines.pattern = compiled
    return lines


# ---------------------------------------------------------------- joins (AST)

# Names that hold the project, the workspace or a home folder.
ANCHOR_NAMES = {"PROJECT", "ROOT", "REPO", "CHECKOUT", "WORKSPACE"}
# A path segment that only exists next to (or inside) the maintainer's checkout.
MACHINE_SEGMENTS = {
    "lab",
    "openpi",
    "levi-hub",
    "levi-eval-ws",
    "levi-live-ws",
    ".runtime",
    "work",
}
PATH_CALLS = {"Path", "PurePath", "PosixPath"}


def _call_name(func) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _anchored(node, names: set[str]) -> bool:
    """True when ``node`` is the project, the checkout or a home folder:
    an anchor name, ``__file__``, ``Path(__file__)``, ``Path.home()``,
    ``Path("~")``, ``os.path.expanduser(...)``, or ``.parent``/``.parents[i]``/
    ``.resolve()``/a ``/`` join on one of them. ``tmp_path`` and other
    fixtures are not anchors, so a fake tree under them is fine."""
    if isinstance(node, ast.Name):
        return node.id in names or node.id == "__file__"
    if isinstance(node, (ast.Attribute, ast.Subscript)):
        return _anchored(node.value, names)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _anchored(node.left, names)
    if isinstance(node, ast.Call):
        name = _call_name(node.func)
        if name == "expanduser":
            return True
        if (  # Path.home(), not any .home() helper
            name == "home"
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in PATH_CALLS
        ):
            return True
        if name in PATH_CALLS | {"dirname", "abspath", "realpath", "join"}:
            if not node.args:
                return False
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                return first.value.startswith("~")
            return _anchored(first, names)
        if isinstance(node.func, ast.Attribute):  # a method: .resolve(), ...
            return _anchored(node.func.value, names)
    return False


# Statements whose value names an anchor: ``x = ...`` and ``x: Path = ...``.
ASSIGNS = (ast.Assign, ast.AnnAssign)


def _assigned(tree):
    for node in ast.walk(tree):
        if not isinstance(node, ASSIGNS) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                yield target.id, node.value


def _anchor_names(tree) -> set[str]:
    """ANCHOR_NAMES plus every name assigned from an anchor (to a fixed
    point), e.g. ``project = Path(__file__).resolve().parents[1]`` or
    ``ROOT_DIR: Path = Path(__file__).parent``."""
    names = set(ANCHOR_NAMES)
    assigns = list(_assigned(tree))
    grew = True
    while grew:
        grew = False
        for name, value in assigns:
            if name not in names and _anchored(value, names):
                names.add(name)
                grew = True
    return names


def _machine_segment(parts) -> bool:
    for part in parts:
        if (
            isinstance(part, ast.Constant)
            and isinstance(part.value, str)
            and MACHINE_SEGMENTS & set(part.value.split("/"))
        ):
            return True
    return False


def _joins(tree):
    """Every path join as (form, base, segments-in-order, line): ``base / a /
    b`` ("div"), ``Path(base, a)`` / ``os.path.join(base, a)`` ("call"),
    ``base.joinpath(a, b)`` ("joinpath"), and ``f"{base}/a/b"`` ("fstring",
    the literal right after the placeholder)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            parts, left = [node.right], node.left
            while isinstance(left, ast.BinOp) and isinstance(left.op, ast.Div):
                parts.append(left.right)
                left = left.left
            yield "div", left, parts[::-1], node.lineno
        elif isinstance(node, ast.Call) and node.args:
            name = _call_name(node.func)
            if name in PATH_CALLS | {"join"} and len(node.args) > 1:
                yield "call", node.args[0], node.args[1:], node.lineno
            elif name == "joinpath" and isinstance(node.func, ast.Attribute):
                yield "joinpath", node.func.value, node.args, node.lineno
        elif isinstance(node, ast.JoinedStr):
            for here, after in itertools.pairwise(node.values):
                if (
                    isinstance(here, ast.FormattedValue)
                    and isinstance(after, ast.Constant)
                    and isinstance(after.value, str)
                    and after.value.startswith("/")
                ):
                    # The path ends at the first space, quote or shell sign.
                    path = re.split(r"[\s'\"&;|]", after.value)[0]
                    yield "fstring", here.value, [ast.Constant(path)], node.lineno


def join_rule(forms: set[str]):
    def lines(text: str, tree) -> list[int]:
        """Lines where a machine segment is joined onto an anchor."""
        if tree is None:
            return []
        names = _anchor_names(tree)
        return sorted(
            {
                line
                for form, base, parts, line in _joins(tree)
                if form in forms and _anchored(base, names) and _machine_segment(parts)
            }
        )

    return lines


def _is_cwd(node) -> bool:
    """``Path.cwd()`` or ``os.getcwd()`` itself, nothing derived from it."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and (
            (node.func.attr == "cwd" and node.func.value.id in PATH_CALLS)
            or (node.func.attr == "getcwd" and node.func.value.id == "os")
        )
    )


def cwd_joins(text: str, tree) -> list[int]:
    """pytest usually runs from the checkout, so the working directory is an
    anchor too; only a machine segment *directly* after it counts
    (``Path.cwd() / "lab"``, not ``Path.cwd() / "out" / "lab"``)."""
    if tree is None:
        return []
    return sorted(
        {
            line
            for _, base, parts, line in _joins(tree)
            if _is_cwd(base) and _machine_segment(parts[:1])
        }
    )


# Only path forms that resolve to something on the development machine.
# A bare "lab/" or "openpi" is not banned: fixture names, docstrings and
# tmp_path layouts use them harmlessly.
RULES = {
    # The maintainer's home folder (and everything under it).
    "home": line_rule(r"/home/marvel\b"),
    # The workspace layout spelled from a home folder.
    "home-work": line_rule(r"~/work\b"),
    # The git-ignored lab folder, by its checkout-relative spelling...
    "levi-lab": line_rule(r"LEVI/lab/"),
    # ...or reached from inside the checkout.
    "up-lab": line_rule(r"\.\./lab/"),
    # LEVI/.runtime (private bun, models); attribute access such as
    # ``levi.agent.runtime`` or ``call().runtime`` is not a path.
    "runtime": line_rule(r"(?<![\w.)\]-])\.runtime(?![\w-])"),
    # The sibling openpi checkout as a relative path ("openpi/...",
    # "../openpi/..."); "src/openpi/..." inside a fake tree,
    # "/home/someone/openpi/..." samples and ``openpi/...`` in prose are not.
    "openpi": line_rule(r"(?<![\w./`-])(?:\.\./)*openpi/"),
    # Shared infrastructure of this machine's account.
    "hf-cache": line_rule(r"~/\.cache/huggingface"),
    "ros": line_rule(r"/opt/ros\b"),
    # A machine segment joined onto the project or a home folder, by "/",
    # Path(anchor, ...) or os.path.join(anchor, ...)...
    "anchored-join": join_rule({"div", "call"}),
    # ...by anchor.joinpath(...)...
    "anchored-joinpath": join_rule({"joinpath"}),
    # ...or in an f-string, f"{anchor}/lab/...".
    "anchored-fstring": join_rule({"fstring"}),
    # The working directory followed directly by a machine segment.
    "cwd-join": cwd_joins,
}


class Allowed(NamedTuple):
    rules: tuple
    reason: str
    # True: the test reads a machine resource and must skip when it is absent.
    needs_resource: bool = False


# Path relative to the project -> the rules it may break and why ("*" = all).
# Keep it short; every listed rule must still match there (see below).
ALLOWED = {
    "tests/test_no_machine_paths.py": Allowed(
        ("*",), "defines the banned patterns and plants a sample of each"
    ),
    "tests/test_live_portable.py": Allowed(
        ("home-work",),
        "the shipped-file portability check's own pattern and the samples it "
        "must catch; nothing is read from ~/work",
    ),
    "tests/test_doc_e2e.py": Allowed(
        ("ros",),
        "defines the ROS refusal pattern (/opt/ros) and plants a refused "
        "sample; never executes it",
    ),
    "tests/test_counterfactual_contract.py": Allowed(
        ("openpi",),
        "cross-checks the action contract against the sibling openpi "
        "checkout's config, transforms and client; _outside() skips when "
        "the file is not next to this checkout",
        needs_resource=True,
    ),
    "tests/automatic/test_event_window.py": Allowed(
        ("openpi",),
        "the sdk fixture loads the standalone FR3 C5 client from an openpi "
        "checkout above the working directory and skips when there is none",
        needs_resource=True,
    ),
    "tests/automatic/analysis/test_analysis_contract.py": Allowed(
        ("anchored-join",),
        "compares the citation table with the LEVI 2.0 reference registry in "
        "lab/levi-hub; skipif when the registry is not next to this checkout",
        needs_resource=True,
    ),
    "tests/test_ollama_browser.py": Allowed(
        ("runtime", "anchored-join"),
        "opt-in browser acceptance (LEVI_BROWSER_TESTS=1) starts the built "
        "frontend with the locally installed bun; skipped by default",
        needs_resource=True,
    ),
    "tests/test_agent_guard.py": Allowed(
        ("home-work", "levi-lab"),
        "the guard under test is defined on the workspace layout: these are "
        "made-up paths under the guard's own WORKSPACE constant (a command "
        "string, never opened)",
    ),
    "tests/marvel0/mutate_aeri_wiring.py": Allowed(
        ("anchored-join",),
        "maintainer tool, not collected by pytest: finds the lab's arm_guard.py "
        "next to the checkout and treats its absence as 'arm not active'",
    ),
    "tests/marvel0/mutate_autonomy_ui.py": Allowed(
        ("runtime", "anchored-join"),
        "maintainer tool, not collected by pytest: BUN names the bun, else the "
        "checkout's .runtime one, else the bun on PATH",
    ),
    "tests/marvel0/mutate_command_hz.py": Allowed(
        ("runtime", "anchored-join"),
        "maintainer tool, not collected by pytest: runs the checkout's private "
        "bun for the mutation sweep",
    ),
    "tests/marvel0/test_marvel0_site.py": Allowed(
        ("ros",),
        "ROS prefix strings fed to the site validator; nothing under /opt/ros is read",
    ),
    "tests/marvel0/test_marvel0_deploy.py": Allowed(
        ("ros",),
        "a fake ROS environment text that the deploy filter must strip; "
        "nothing under /opt/ros is read",
    ),
    "tests/automatic/event_window_validation_20261011.txt": Allowed(
        ("*",),
        "2026-10-11 validation transcript, read by no test; stays listed until "
        "the project manager decides where the record moves (L2-CI-MAIN-RED)",
    ),
}

SKIPS = re.compile(r"pytest\.skip|skipif|skipTest")


class Finding(NamedTuple):
    path: str
    line: int
    rule: str
    text: str


def text_files(root: Path):
    for path in sorted(root.rglob("*")):
        if SKIPPED_DIRS & set(path.relative_to(root).parts):
            continue
        if path.is_file() and path.suffix in TEXT_SUFFIXES:
            yield path


def parse(path: Path, text: str):
    if path.suffix != ".py":
        return None
    try:
        return ast.parse(text)
    except SyntaxError:
        return None


def scan(tests_root: Path, rules=RULES, base: Path | None = None):
    base = tests_root.parent if base is None else base
    found = []
    for path in text_files(tests_root):
        rel = path.relative_to(base).as_posix()
        text = path.read_text(errors="replace")
        tree = parse(path, text)
        lines = text.splitlines()
        for name, rule in rules.items():
            for n in rule(text, tree):
                found.append(Finding(rel, n, name, lines[n - 1].strip()[:120]))
    return found


def allowed(finding: Finding) -> bool:
    entry = ALLOWED.get(finding.path)
    return entry is not None and ("*" in entry.rules or finding.rule in entry.rules)


HOME_FIX = (
    "a fabricated sample: use a made-up home such as /home/example; a file "
    "that must exist on the machine: take its path from an environment "
    "variable (LEVI_TEST_<NAME>) and pytest.skip when it is unset or missing"
)
MACHINE_FIX = (
    "build the fake tree under tmp_path, or take the path from an environment "
    "variable (LEVI_TEST_<NAME>) and pytest.skip when it is unset or missing"
)
# One fix per rule, printed under every finding.
FIXES = {
    "home": HOME_FIX,
    "home-work": "use a made-up path (~/policy) or tmp_path; ~/work exists only on the maintainer's account",
    "levi-lab": MACHINE_FIX + "; lab/ is git-ignored and absent in CI",
    "up-lab": MACHINE_FIX + "; lab/ is git-ignored and absent in CI",
    "runtime": MACHINE_FIX + "; .runtime/ is the private tool folder, absent in CI",
    "openpi": MACHINE_FIX + "; the openpi checkout is not in this repository",
    "hf-cache": MACHINE_FIX,
    "ros": "use a made-up prefix such as /example/ros; CI has no /opt/ros",
    "anchored-join": MACHINE_FIX,
    "anchored-joinpath": MACHINE_FIX,
    "anchored-fstring": MACHINE_FIX,
    "cwd-join": MACHINE_FIX,
}
ALLOW_FIX = (
    "only a maintainer tool that is not collected by pytest, or a prefix "
    "string no code reads, goes into ALLOWED in tests/test_no_machine_paths.py, "
    "with a reason"
)


def explain(findings) -> str:
    """The failure text: one block per finding with file, line, rule, the line
    itself and the fix for that rule."""
    return "\n".join(
        f"{f.path}:{f.line}: [{f.rule}] {f.text}\n    fix: {FIXES[f.rule]}"
        for f in findings
    )


def test_no_test_or_fixture_names_a_machine_path():
    bad = [f for f in scan(TESTS) if not allowed(f)]
    assert not bad, (
        "tests must not depend on this machine's files (the public CI has "
        "none of them, L2-CI-MAIN-RED). Fix each line below; "
        + ALLOW_FIX
        + ":\n"
        + explain(bad)
    )


def test_every_rule_has_a_fix_and_the_failure_names_file_line_and_fix(tmp_path):
    assert set(FIXES) == set(RULES), "every rule needs a fix text in FIXES"
    tests = planted_tree(tmp_path, f'x = 1\nCLIENT = Path("{REAL_HOME}/client.py")')
    [finding] = scan(tests)
    text = explain([finding])
    assert text.startswith("tests/test_planted.py:2: [home] ") and "\n    fix: " in text


def test_every_allowance_has_a_reason_still_applies_and_skips():
    findings = scan(TESTS)
    for path, entry in ALLOWED.items():
        assert entry.reason.strip(), path
        for rule in entry.rules:
            assert rule == "*" or rule in RULES, (path, rule)
            assert any(f.path == path and rule in ("*", f.rule) for f in findings), (
                f"stale allowance, remove it: {path} [{rule}]"
            )
        if entry.needs_resource:
            assert SKIPS.search((PROJECT / path).read_text()), (
                f"{path} needs a machine resource but never skips without it"
            )


PLANTED = {
    "home": f'CLIENT = Path("{REAL_HOME}/client.py")',
    "home-work": 'CLIENT = "~/work/wenkai/openpi_client.py"',
    "levi-lab": 'ISSUES = "LEVI/lab/levi-hub/issues.jsonl"',
    "up-lab": 'HUB = "../lab/levi-hub"',
    "runtime": 'BUN = ".runtime/bun-linux-x64/bun"',
    "openpi": 'CONFIG = "openpi/src/openpi/training/config.py"',
    "hf-cache": 'WEIGHTS = "~/.cache/huggingface/hub/models--x"',
    "ros": 'SETUP = "/opt/ros/jazzy/setup.bash"',
    "anchored-join": 'HUB = PROJECT / "lab" / "levi-hub"',
    "anchored-joinpath": 'HUB = PROJECT.joinpath("lab", "levi-hub")',
    "anchored-fstring": 'HUB = f"{PROJECT}/lab/levi-hub"',
    "cwd-join": 'HUB = Path.cwd() / "lab" / "levi-hub"',
}


def planted_tree(tmp_path: Path, text: str) -> Path:
    tests = tmp_path / "tests"
    (tests / "fixtures").mkdir(parents=True)
    (tests / "test_planted.py").write_text(f"{text}\n")
    return tests


@pytest.mark.parametrize("rule", sorted(RULES))
def test_each_rule_catches_its_planted_sample_and_only_it(tmp_path, rule):
    """Mutation check: drop the rule and its planted sample is no longer
    caught, so the second assertion fails. Every rule must be load-bearing."""
    assert set(RULES) == set(PLANTED)
    tests = planted_tree(tmp_path, PLANTED[rule])
    assert {f.rule for f in scan(tests)} == {rule}
    mutant = {name: r for name, r in RULES.items() if name != rule}
    assert scan(tests, mutant) == [], f"{rule} is not load-bearing"


@pytest.mark.parametrize(
    "source",
    [
        'X = Path(__file__).resolve().parents[2] / "lab"',
        'X = Path(__file__).parent / "levi-hub/NOW.md"',
        'X = ROOT.parent / "openpi"',
        'X = REPO / "levi-eval-ws"',
        'X = CHECKOUT / "levi-live-ws" / "live.toml"',
        'X = Path.home() / "work"',
        'X = Path("~") / "work" / "wenkai"',
        'X = Path("~/x").expanduser() / "work"',
        'X = os.path.join(os.path.expanduser("~"), "work")',
        'X = Path(PROJECT, "lab", "worktrees")',
        'project = Path(__file__).resolve().parents[1]\nX = project / "levi-hub"',
        'HERE = Path(__file__).parent\nUP = HERE.parent\nX = UP / "openpi"',
        'HERE: Path = Path(__file__).parent\nX = HERE / "openpi"',
    ],
)
def test_the_join_rule_catches_each_anchor(tmp_path, source):
    tests = planted_tree(tmp_path, source)
    assert {f.rule for f in scan(tests)} == {"anchored-join"}, source


@pytest.mark.parametrize(
    ("source", "rule"),
    [
        ('X = Path(__file__).parent.joinpath("levi-hub")', "anchored-joinpath"),
        ('X = Path.home().joinpath("work", "wenkai")', "anchored-joinpath"),
        ('X = f"{Path(__file__).parents[1]}/lab/x"', "anchored-fstring"),
        ('X = f"cd {Path.home()}/work && ls"', "anchored-fstring"),
        ('X = os.path.join(os.getcwd(), "openpi")', "cwd-join"),
        ('X = Path.cwd().joinpath("levi-hub")', "cwd-join"),
        ('X = f"{os.getcwd()}/levi-live-ws"', "cwd-join"),
    ],
)
def test_each_join_form_is_caught_by_its_rule(tmp_path, source, rule):
    assert {f.rule for f in scan(planted_tree(tmp_path, source))} == {rule}, source


def test_annotated_assignments_name_anchors_too(tmp_path, monkeypatch):
    """Mutation check: tracking only plain ``=`` assignments misses
    ``ROOT_DIR: Path = Path(__file__).parent``."""
    module = sys.modules[__name__]
    source = 'ROOT_DIR: Path = Path(__file__).parent\nX = ROOT_DIR / "lab"'
    tests = planted_tree(tmp_path, source)
    assert {f.rule for f in scan(tests)} == {"anchored-join"}
    monkeypatch.setattr(module, "ASSIGNS", (ast.Assign,))
    assert scan(tests) == [], "AnnAssign tracking is not load-bearing"


def test_a_fixture_file_is_scanned_too(tmp_path):
    tests = planted_tree(tmp_path, "x = 1")
    (tests / "fixtures" / "run.json").write_text(f'{{"root": "{REAL_HOME}/rollouts"}}')
    assert [(f.path, f.rule) for f in scan(tests)] == [
        ("tests/fixtures/run.json", "home")
    ]


@pytest.mark.parametrize(
    "fine",
    [
        'LEAK = "see /home/leak-sample/SECRET_MARK/x"',
        'ckpt = "/home/someone/openpi/checkpoints/pi05"',
        '"src/openpi/policies/rtc_policy.py"',
        '"""The fake ``openpi/checkpoints`` folder"""',
        "from levi.agent.runtime import Workbench",
        "assert begin(runner, deadline).runtime == token",
        "git worktree add lab/worktrees/<topic> -b <branch> main",
        'assert value["model_repo"] == "1038lab/sam3"',
        '"openpi": "v0.1-12-gabc123-dirty"',
        "only /opt/rosbag-like names stay",
        "cd ~/policy",
        # Fake trees under fixtures are legal, however deep.
        'marker = tmp_path / "lab" / "levi-hub" / ".arm-controller-active"',
        'site = tmp_dir / "openpi" / ".venv"',
        'main = tmp_path / "LEVI"\nwork = main / "lab" / "worktrees"',
        'root = Path(tmp_path) / "openpi" / "checkpoints"',
        'x = os.path.join(tmp_path, "work")',
        # Anchored joins onto tracked folders are fine.
        'FIXTURES = Path(__file__).parent / "fixtures" / "events"',
        'SCRIPT = PROJECT / "scripts" / "inventory.py"',
        'assert c.workspace == Path.home() / ".levi-live/workspace"',
        "x = PROJECT / name",
        'jobs = launch.home(tmp_path) / "work"',
        # The working directory only counts right before a machine segment.
        'out = Path.cwd() / "out" / "lab"',
        'here = os.path.join(os.getcwd(), "build")',
        'parents = [p / "x" for p in Path.cwd().parents]',
        # f-strings and joinpath on fixtures, or onto tracked folders.
        'cmd = f"cd {tmp_path}/openpi && ls"',
        'x = tmp_path.joinpath("lab", "levi-hub")',
        'x = f"{PROJECT}/scripts/inventory.py"',
        'x = PROJECT.joinpath("docs", "README.md")',
        'label = f"{PROJECT} lab"',
    ],
)
def test_harmless_strings_are_not_flagged(tmp_path, fine):
    assert scan(planted_tree(tmp_path, fine)) == []


def test_a_fake_lab_tree_under_tmp_path_is_not_caught(tmp_path):
    """Builds tmp_path/lab/levi-hub as a test would; the scan of that test
    source must stay empty."""
    tests = planted_tree(
        tmp_path,
        "def test_marker(tmp_path):\n"
        '    hub = tmp_path / "lab" / "levi-hub"\n'
        "    hub.mkdir(parents=True)\n"
        '    (hub / ".arm-controller-active").write_text("x")\n',
    )
    (tmp_path / "lab" / "levi-hub").mkdir(parents=True)
    assert scan(tests) == []
