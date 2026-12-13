"""Markdown summary and error annotations for the failed tests in a pytest JUnit XML file.

``python3 scripts/ci_junit_summary.py junit.xml`` appends the summary to
``$GITHUB_STEP_SUMMARY`` (stdout when unset) and, on GitHub Actions, prints
one ``::error`` annotation per failed test on stdout. Annotations are the one
part of a run readable without signing in, and the first line of a failure
message is often only ``assert False``, so each failed test also carries its
pytest ``E`` lines (with the ``where`` lines of the assertion rewrite), its
crash location, its duration and the runner's load average (a failure that
only happens on a loaded runner shows up as a high load). No ``--showlocals``:
the repository is public and local variables can hold paths or secrets, and
home directories and token-shaped strings are scrubbed from what is published.
A missing, empty or truncated junit (pytest killed) gives an "unreadable"
summary and one annotation, and exit status 0: the pytest step already failed.

Rerun (scripts/ci_legs.py reruns the failed tests once, serially, in a second junit file):
``ci_junit_summary.py junit.xml [rerun.xml]`` summarizes the failures that remain after the
rerun; ``--failed junit.xml`` prints the failed tests' node ids (exit 1 when one cannot be
named); ``--flaky junit.xml rerun.xml`` prints one ``::warning title=FLAKY-ON-RERUN::
FLAKY-ON-RERUN <nodeid>`` per test that failed first and passed on the rerun (the hub's
ci_status.py reads those lines), and adds them to the step summary.
Standard library only: it runs with the runner's system Python, before or
without the venv.
"""

import html
import importlib.util
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_CASES = 50
MAX_MESSAGE = 300
MAX_DETAIL_LINES = 15
MAX_DETAIL_CHARS = 1500

# pytest prints the failing assertion as ``E   ...`` lines; the rewritten
# sub-expressions follow as ``+  where ...`` and ``+    and ...`` (also after ``E``).
_E_LINE = re.compile(r"^E(\s|$)")
_WHERE_LINE = re.compile(r"^\s*\+\s+(where|and)\s")
_LOCATION = re.compile(r"^[^\s:]+\.py:\d+: ")
# The repository is public and an ``E`` line can show a path or the value of a
# variable (assertion rewriting prints both sides), so home directories and
# token-shaped strings are scrubbed before anything is published.
_HOME = re.compile(r"(?:/home|/Users)/[^/\s]+/")
_TOKEN = re.compile(r"(?<!\w)(?:ghp_|gho_|github_pat_|sk-|hf_)[\w-]{16,}")


def scrub(text: str) -> str:
    return _TOKEN.sub("<redacted>", _HOME.sub("~/", text))


def _annotations_module():
    spec = importlib.util.spec_from_file_location(
        "levi_ci_annotations", Path(__file__).resolve().with_name("ci_annotations.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def detail(text: str) -> str:
    """The crash location and ``E``/``where`` lines of a failure text, bounded."""
    lines = text.splitlines()
    locations = [ln for ln in lines if _LOCATION.match(ln)]
    picked = locations[-1:] + [
        ln.rstrip() for ln in lines if _E_LINE.match(ln) or _WHERE_LINE.match(ln)
    ]
    out = "\n".join(picked[:MAX_DETAIL_LINES])
    if len(picked) > MAX_DETAIL_LINES or len(out) > MAX_DETAIL_CHARS:
        out = out[:MAX_DETAIL_CHARS].rstrip() + "\n... cut"
    return out


def load_average() -> str:
    try:
        return " ".join(f"{x:.2f}" for x in os.getloadavg())
    except OSError:
        return "n/a"


def cell(text: str, code: bool = False) -> str:
    """One table cell: no column breaks, no code-span ends, no HTML tags.

    Inside a code span HTML is shown as typed, so only plain cells are escaped.
    """
    if not code:
        text = html.escape(text, quote=False)
    return text.replace("|", "\\|").replace("`", "'")


def failures(path: Path) -> tuple[dict[str, int], list[dict[str, str]]]:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    bad: list[dict[str, str]] = []
    for suite in suites:
        for key in totals:
            totals[key] += int(suite.get(key, 0) or 0)
        for case in suite.iter("testcase"):
            for kind in ("failure", "error"):
                node = case.find(kind)
                if node is None:
                    continue
                message = (node.get("message") or node.text or "").strip()
                first = message.splitlines()[0] if message else ""
                name = f"{case.get('classname', '')}::{case.get('name', '')}"
                bad.append(
                    {
                        "kind": kind,
                        "name": scrub(name),
                        "first": scrub(first[:MAX_MESSAGE]),
                        "detail": scrub(detail(node.text or "")),
                        "seconds": case.get("time", "?"),
                    }
                )
    return totals, bad


def read(path: Path) -> tuple[dict[str, int], list[dict[str, str]]] | str:
    """The totals and failed cases, or the reason the file cannot be used."""
    if not path.is_file():
        return "file missing (pytest did not finish)"
    try:
        return failures(path)
    except OSError as error:
        return scrub(f"{type(error).__name__}: {error.strerror or error}")
    except ET.ParseError as error:
        return f"not valid XML, pytest was probably killed ({error})"


def facts(case: dict[str, str], load: str) -> str:
    return f"duration {case['seconds']} s, runner load average {load}"


def fence(text: str) -> str:
    """A code fence longer than any backtick run in the text."""
    ticks = "`" * max([3, *(len(m) + 1 for m in re.findall("`+", text))])
    return f"{ticks}\n{text}\n{ticks}"


def summary(path: Path, load: str | None = None) -> str:
    got = read(path)
    if isinstance(got, str):
        return f"### pytest\n\nJUnit file unreadable: {cell(got)}\n\n`{cell(scrub(str(path)), code=True)}`\n"
    totals, bad = got
    load = load_average() if load is None else load
    lines = [
        "### pytest",
        "",
        "{tests} tests, {failures} failed, {errors} errors, {skipped} skipped".format(
            **totals
        ),
        "",
    ]
    if bad:
        lines += ["| | test | message |", "|---|---|---|"]
        for case in bad[:MAX_CASES]:
            lines.append(
                f"| {case['kind']} | `{cell(case['name'], code=True)}` | {cell(case['first'])} |"
            )
        if len(bad) > MAX_CASES:
            lines.append(f"\n{len(bad) - MAX_CASES} more not shown.")
        for case in bad[:MAX_CASES]:
            lines += [
                "",
                f"#### `{cell(case['name'], code=True)}`",
                "",
                facts(case, load),
            ]
            if case["detail"]:
                lines += ["", fence(case["detail"])]
    return "\n".join(lines) + "\n"


def annotations(path: Path, load: str | None = None) -> list[str]:
    """One ``::error`` line per failed test (GitHub keeps 10 per step)."""
    ann = _annotations_module()
    got = read(path)
    if isinstance(got, str):
        return [
            f"::error title={ann.escape_prop('pytest: no usable junit.xml')}::{ann.escape_data(got)}"
        ]
    load = load_average() if load is None else load
    out = []
    for case in got[1][: ann.MAX_ANNOTATIONS]:
        body = "\n".join(
            part for part in (case["first"], case["detail"], facts(case, load)) if part
        )
        title = f"{case['kind']}: {case['name']}"[:200]
        out.append(f"::error title={ann.escape_prop(title)}::{ann.escape_data(body)}")
    return out


# The junit files carry `file` only in family xunit1 (the pytest legs of scripts/ci_legs.py set it).
def case_nodeid(case: ET.Element) -> str | None:
    file = case.get("file") or ""
    classname = case.get("classname") or ""
    module = file[: -len(".py")].replace("/", ".") if file.endswith(".py") else ""
    if not module or not (classname == module or classname.startswith(module + ".")):
        return None
    classes = classname[len(module) + 1 :].replace(".", "::")
    return "::".join(part for part in (file, classes, case.get("name") or "") if part)


# node id -> "failed", "skipped" or "passed" (a failure or error in any case of the id wins, then a skip); None as a key
# marks a failed case whose node id cannot be named. junit writes a skip and an xfail both as <skipped>: neither is a
# failure to rerun, and neither counts as passing on the rerun (ci-legs re-review N1).
def outcomes(path: Path) -> dict[str | None, str]:
    rank = {"passed": 0, "skipped": 1, "failed": 2}
    found: dict[str | None, str] = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            state = "failed"
        else:
            state = "skipped" if case.find("skipped") is not None else "passed"
        nodeid = case_nodeid(case)
        if nodeid is None and state != "failed":
            continue
        found[nodeid] = max(found.get(nodeid, "passed"), state, key=rank.__getitem__)
    return found


def failed_ids(path: Path) -> list[str]:
    got = outcomes(path)
    if None in got:
        raise ValueError("a failed test has no node id (junit_family=xunit1 gives the file)")
    return sorted(name for name, state in got.items() if state == "failed" and name)


def flaky_ids(first: Path, rerun: Path) -> list[str]:
    again = outcomes(rerun)
    return [name for name in failed_ids(first) if again.get(name) == "passed"]


def flaky_annotations(first: Path, rerun: Path) -> list[str]:
    ann = _annotations_module()
    return [
        f"::warning title=FLAKY-ON-RERUN::{ann.escape_data(f'FLAKY-ON-RERUN {scrub(name)}')}"
        for name in flaky_ids(first, rerun)
    ]


def flaky_summary(first: Path, rerun: Path) -> str:
    names = flaky_ids(first, rerun)
    if not names:
        return ""
    note = "failed on the first run and passed when only the failed tests were rerun serially"
    head = [f"### pytest: FLAKY-ON-RERUN ({len(names)})", "", note, "", "| test | first run | rerun |", "|---|---|---|"]
    return "\n".join([*head, *(f"| `{cell(scrub(n), code=True)}` | failed | passed |" for n in names)]) + "\n"


def rerun_note(first: Path, rerun: Path) -> str:
    before, after = failures(first)[0], failures(rerun)[0]
    return (
        f"### pytest rerun\n\n{before['failures'] + before['errors']} test(s) failed on the first run; "
        f"the serial rerun of the failed tests had {after['failures'] + after['errors']} failure(s).\n\n"
    )


def emit_flaky(first: Path, rerun: Path, environ: dict[str, str]) -> None:
    for line in flaky_annotations(first, rerun):
        print(line)
    text = flaky_summary(first, rerun)
    target = environ.get("GITHUB_STEP_SUMMARY")
    if target and text:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text)


def print_failed(path: Path) -> int:
    try:
        ids = failed_ids(path)
    except (ValueError, OSError, ET.ParseError) as error:
        print(f"ci_junit_summary: {error}", file=sys.stderr)
        return 1
    if not ids:
        print("ci_junit_summary: no failed test in the junit file", file=sys.stderr)
        return 1
    print("\n".join(ids))
    return 0


def main(argv: list[str], environ: dict[str, str]) -> int:
    if argv[1] == "--failed":
        return print_failed(Path(argv[2]))
    if argv[1] == "--flaky":
        emit_flaky(Path(argv[2]), Path(argv[3]), environ)
        return 0
    first = Path(argv[1])
    rerun = Path(argv[2]) if len(argv) > 2 and Path(argv[2]).is_file() else None
    path = rerun or first
    text = summary(path)
    if rerun and not isinstance(read(first), str) and not isinstance(read(rerun), str):
        text = rerun_note(first, rerun) + text
    target = environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text)
    else:
        sys.stdout.write(text)
    if environ.get("GITHUB_ACTIONS") == "true":
        for line in annotations(path):
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv, dict(os.environ)))
