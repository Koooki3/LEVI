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


def main(argv: list[str], environ: dict[str, str]) -> None:
    path = Path(argv[1])
    text = summary(path)
    target = environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text)
    else:
        sys.stdout.write(text)
    if environ.get("GITHUB_ACTIONS") == "true":
        for line in annotations(path):
            print(line)


if __name__ == "__main__":
    main(sys.argv, dict(os.environ))
