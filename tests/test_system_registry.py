# tests/system_tests.txt lists the test files that start real subprocesses or PTYs, open sockets or fake
# servers, read /proc or send signals. CI runs them in the `python (system)` job (two workers, so
# they do not compete with each other and with the fast tests for the runner's four cpus), every
# other file in `python (unit)`. A file in the wrong job still runs, so a wrong entry costs time and
# flakiness, never coverage (scripts/ci_legs.py partition-check compares the two jobs with one full
# collection); this test keeps the list complete.
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ci_legs

REGISTRY = ROOT / ci_legs.SYSTEM_REGISTRY
MODULES = {"subprocess", "pty", "socket", "socketserver"}
CALLS = {"fork", "forkpty", "killpg", "setsid", "urlopen", "kill", "send_signal", "Popen"}
FIX = "python3 tests/test_system_registry.py --add"


def list_test_files(root: Path) -> list[Path]:
    found = [*(root / "tests").rglob("test_*.py"), *(root / "tests").rglob("*_test.py")]
    return sorted({path for path in found if "__pycache__" not in path.parts})


def system_usage(source: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {f"import {a.name}" for a in node.names if a.name.split(".")[0] in MODULES or a.name == "http.server"}
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.split(".")[0] in MODULES or module == "http.server":
                found.add(f"from {module} import ...")
            found |= {f"import {a.name}" for a in node.names if a.name in CALLS}
            found |= {f"from http import {a.name}" for a in node.names if module == "http" and a.name == "server"}
        elif isinstance(node, ast.Attribute) and node.attr in CALLS:
            found.add(f".{node.attr}")
        elif isinstance(node, ast.Name) and node.id in CALLS:
            found.add(node.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "/proc" in node.value:
            found.add("a /proc path")
    return found


def scan(root: Path) -> dict[str, set[str]]:
    usage = {path.relative_to(root).as_posix(): system_usage(path.read_text(encoding="utf-8")) for path in list_test_files(root)}
    return {name: found for name, found in usage.items() if found}


def registered(root: Path) -> list[str]:
    return ci_legs.registry(root)


def test_every_test_file_that_starts_processes_or_opens_sockets_is_registered():
    listed = set(registered(ROOT))
    missing = {name: found for name, found in scan(ROOT).items() if name not in listed}
    lines = [f"  {name}: {', '.join(sorted(found))}" for name, found in sorted(missing.items())]
    assert not missing, (
        f"{len(missing)} test file(s) use subprocesses, PTYs, sockets, /proc or signals but are not in "
        f"{ci_legs.SYSTEM_REGISTRY}, so they would run in the fast `python (unit)` job:\n" + "\n".join(lines)
        + f"\nfix: run `{FIX}` (appends them, sorted), or rewrite the test so it needs none of these"
    )


def test_the_registry_is_sorted_without_duplicates_and_names_existing_test_files():
    names = registered(ROOT)
    assert names == sorted(set(names)), f"{ci_legs.SYSTEM_REGISTRY} must be sorted and without duplicates (`{FIX}` rewrites it)"
    absent = [name for name in names if not (ROOT / name).is_file()]
    assert not absent, f"{ci_legs.SYSTEM_REGISTRY} lists files that do not exist (a renamed or deleted test): {absent}"
    assert all(Path(name).name.startswith("test_") or name.endswith("_test.py") for name in names), names


def test_the_scan_reads_each_kind_of_usage():
    kinds = {
        "import subprocess\n": "import subprocess",
        "from socket import socket\n": "from socket import ...",
        "import http.server\n": "import http.server",
        "from http import server\n": "from http import server",
        "import os\nos.killpg(1, 2)\n": ".killpg",
        "from os import setsid\n": "import setsid",
        "from urllib.request import urlopen\n": "import urlopen",
        "x = open('/proc/self/stat')\n": "a /proc path",
        "import pty\n": "import pty",
    }
    for source, expected in kinds.items():
        assert expected in system_usage(source), (source, system_usage(source))
    assert system_usage("import json\nx = 'a socket in a string'\n# subprocess in a comment\n") == set()


def test_the_scan_names_an_unregistered_file_and_the_fix(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_uses.py").write_text("import subprocess\n")
    (tmp_path / "tests" / "test_plain.py").write_text("def test_a():\n    pass\n")
    (tmp_path / "tests" / "helper.py").write_text("import subprocess\n")
    assert scan(tmp_path) == {"tests/test_uses.py": {"import subprocess"}}


def add_missing() -> None:
    names = sorted({*registered(ROOT), *scan(ROOT)})
    header = [line for line in REGISTRY.read_text(encoding="utf-8").splitlines() if line.startswith("#")]
    REGISTRY.write_text("\n".join([*header, *names]) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:] != ["--add"]:
        sys.exit(f"usage: {sys.argv[0]} --add")
    add_missing()
