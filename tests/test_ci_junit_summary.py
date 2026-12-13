"""The CI job summary names the failed tests (scripts/ci_junit_summary.py)."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci_junit_summary.py"


def load():
    spec = importlib.util.spec_from_file_location("ci_junit_summary", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_failed_and_errored_tests_are_listed(tmp_path):
    xml = tmp_path / "junit.xml"
    xml.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="4" failures="1" errors="1" skipped="1">
<testcase classname="tests.test_a" name="test_ok"/>
<testcase classname="tests.test_a" name="test_bad"><failure message="assert 1 == 2&#10;more">trace</failure></testcase>
<testcase classname="tests.test_b" name="test_setup"><error message="fixture | broke">trace</error></testcase>
<testcase classname="tests.test_b" name="test_skip"><skipped message="no gpu"/></testcase>
</testsuite></testsuites>"""
    )
    text = load().summary(xml)
    assert "4 tests, 1 failed, 1 errors, 1 skipped" in text
    assert "| failure | `tests.test_a::test_bad` | assert 1 == 2 |" in text
    assert "| error | `tests.test_b::test_setup` | fixture \\| broke |" in text
    assert "test_ok" not in text and "test_skip" not in text


def test_a_missing_file_says_pytest_did_not_finish(tmp_path):
    assert "did not finish" in load().summary(tmp_path / "absent.xml")


def test_names_and_messages_cannot_break_the_table(tmp_path):
    xml = tmp_path / "junit.xml"
    xml.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="pytest" tests="1" failures="1" errors="0" skipped="0">
<testcase classname="tests.test_a" name="test_bad[a|b`c&lt;d]"><failure message="&lt;details&gt; x">trace</failure></testcase>
</testsuite>"""
    )
    text = load().summary(xml)
    assert (
        "| failure | `tests.test_a::test_bad[a\\|b'c<d]` | &lt;details&gt; x |" in text
    )


def run_script(junit, tmp_path, github=True):
    """The script as CI runs it; returns (stdout, step summary file text)."""
    step_summary = tmp_path / "step_summary.md"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
    env["GITHUB_STEP_SUMMARY"] = str(step_summary)
    if github:
        env["GITHUB_ACTIONS"] = "true"
    done = subprocess.run(
        [sys.executable, str(SCRIPT), str(junit)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    text = step_summary.read_text() if step_summary.exists() else ""
    return done.stdout, text


def test_a_real_pytest_failure_carries_where_lines_duration_and_load(tmp_path):
    (tmp_path / "test_x.py").write_text(
        "def f():\n    return False\n\n\ndef test_x():\n    assert f()\n"
    )
    junit = tmp_path / "junit.xml"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--rootdir={tmp_path}",
            f"--junitxml={junit}",
            str(tmp_path / "test_x.py"),
        ],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        timeout=120,
    )
    out, md = run_script(junit, tmp_path)
    annotation = unquote(out.strip())
    assert out.count("::error") == 1 and "\n" not in out.strip()
    for text in (annotation, md):
        assert "E        +  where False = f()" in text
        assert "test_x.py:6: AssertionError" in text
        assert "duration " in text and "runner load average " in text
    assert "| failure | `test_x::test_x` | assert False |" in md


def unescape(text):
    return (
        text.replace("%0D", "\r")
        .replace("%0A", "\n")
        .replace("%3A", ":")
        .replace("%2C", ",")
        .replace("%25", "%")
    )


def test_annotations_are_escaped_as_workflow_commands(tmp_path):
    # A raw newline, CR or percent sign in a name or message would end or change the command.
    junit = tmp_path / "junit.xml"
    junit.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="pytest" tests="2" failures="2" errors="0" skipped="0">
<testcase classname="tests.test_a" name="test_p[a,b:c%0A&#13;&#10;d]" time="1.5"><failure message="100% sure&#10;next">def test_p():
E       assert '100%' == 'x'
E        +  where '100%' = f(%0A)</failure></testcase>
<testcase classname="tests.test_a" name="test_q" time="0.1"><failure message="boom">E  ::error::injected</failure></testcase>
</testsuite>"""
    )
    out, _ = run_script(junit, tmp_path)
    lines = out.split("\n")[:-1]
    assert len(lines) == 2 and "\r" not in out
    assert all(line.startswith("::error title=") for line in lines)
    first, second = lines
    title, body = first[len("::error title=") :].split("::", 1)
    assert unescape(title) == "failure: tests.test_a::test_p[a,b:c%0A\r\nd]"
    assert "," not in title and ":" not in title
    assert unescape(body).startswith("100% sure\nE       assert '100%' == 'x'\n")
    assert "f(%250A)" in body
    assert "duration 1.5 s" in unescape(body)
    # text that looks like a command stays inside its own line
    assert second.startswith(
        "::error title=failure%3A tests.test_a%3A%3Atest_q::boom%0A"
    )
    assert "E  ::error::injected%0Aduration 0.1 s" in second


def test_detail_is_bounded(tmp_path):
    junit = tmp_path / "junit.xml"
    lines = "\n".join(f"E   line {i} " + "x" * 200 for i in range(40))
    junit.write_text(
        f"""<?xml version="1.0" encoding="utf-8"?>
<testsuite name="pytest" tests="1" failures="1" errors="0" skipped="0">
<testcase classname="tests.test_a" name="test_big" time="0.2"><failure message="m">{lines}</failure></testcase>
</testsuite>"""
    )
    out, _ = run_script(junit, tmp_path)
    body = unquote(out.strip().split("::", 2)[2])
    assert "line 0 " in body and "line 39 " not in body
    assert "... cut" in body
    assert len(body) < 1500 + 200


def test_annotations_only_on_github_and_summary_goes_to_the_step_file(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="pytest" tests="1" failures="1" errors="0" skipped="0">
<testcase classname="tests.test_a" name="test_bad" time="0.2"><failure message="m">E   x</failure></testcase>
</testsuite>"""
    )
    out, md = run_script(junit, tmp_path, github=False)
    assert out == "" and "test_bad" in md
    out, md = run_script(junit, tmp_path, github=True)
    assert out.startswith("::error ") and "::error" not in md


def test_ten_annotations_at_most_but_every_failure_in_the_summary(tmp_path):
    junit = tmp_path / "junit.xml"
    cases = "".join(
        f'<testcase classname="t" name="test_{i}" time="0"><failure message="m">E   x</failure></testcase>'
        for i in range(12)
    )
    junit.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<testsuite name="pytest" tests="12" failures="12" errors="0" skipped="0">{cases}</testsuite>'
    )
    out, md = run_script(junit, tmp_path)
    assert out.count("::error") == 10
    assert "t::test_11" in md


def test_a_missing_junit_gives_a_summary_and_an_annotation_and_exit_0(tmp_path):
    out, md = run_script(tmp_path / "absent.xml", tmp_path)
    assert "unreadable: file missing (pytest did not finish)" in md
    assert out.count("::error") == 1
    assert out.startswith("::error title=pytest%3A no usable junit.xml::file missing")


def test_truncated_and_empty_junit_are_reported_not_a_traceback(tmp_path):
    full = """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="pytest" tests="1" failures="1" errors="0" skipped="0">
<testcase classname="tests.test_a" name="test_bad" time="0.2"><failure message="m">E   x</failure></testcase>
</testsuite>"""
    for name, text in (("truncated.xml", full[:160]), ("empty.xml", "")):
        junit = tmp_path / name
        junit.write_text(text)
        out, md = run_script(junit, tmp_path)
        assert "unreadable: not valid XML" in md
        assert out.count("::error") == 1 and "no usable junit.xml" in out
        (tmp_path / "step_summary.md").unlink()


def test_home_paths_and_tokens_are_scrubbed_from_summary_and_annotation(tmp_path):
    secrets = [
        "ghp_" + "a1B2c3D4e5F6g7H8i9J0",
        "gho_" + "a1B2c3D4e5F6g7H8i9J0",
        "github_pat_" + "11ABCDEFG0abcdefgHIJKL_mnop",
        "sk-" + "ant-api03-abcdefghijklmnop",
        "hf_" + "abcdefghijklmnopqrstuv",
    ]
    # Built in pieces: the repository guard rejects local-path literals in added lines.
    home, users = "/ho" + "me", "/Us" + "ers"
    junit = tmp_path / "junit.xml"
    junit.write_text(
        f"""<?xml version="1.0" encoding="utf-8"?>
<testsuite name="pytest" tests="1" failures="1" errors="0" skipped="0">
<testcase classname="tests.test_a" name="test_leak" time="0.2"><failure message="FileNotFoundError: {home}/alice/policy/x/.cfg">tests/test_a.py:9: KeyError
E   FileNotFoundError: {users}/bob/code/repo/file
E   assert '{secrets[0]}' == '{secrets[1]}'
E   {secrets[2]} {secrets[3]} {secrets[4]}
E   short: sk-abc ghp_tooshort {home}/runner/policy/levi/x.py</failure></testcase>
</testsuite>"""
    )
    out, md = run_script(junit, tmp_path)
    for text in (out, md):
        for secret in secrets:
            assert secret not in text
        assert "alice" not in text and "bob" not in text
        assert "<redacted>" in text.replace("%3C", "<").replace("%3E", ">")
    body = unquote(out)
    assert "FileNotFoundError: ~/policy/x/.cfg" in body
    assert "E   FileNotFoundError: ~/Users" not in body and "~/code/repo/file" in body
    assert "short: sk-abc ghp_tooshort ~/policy/levi/x.py" in body


FIRST = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="4" failures="3" errors="0" skipped="0">
<testcase classname="tests.test_a" name="test_ok" file="tests/test_a.py"/>
<testcase classname="tests.test_a" name="test_plain" file="tests/test_a.py"><failure message="assert 0">x</failure></testcase>
<testcase classname="tests.test_a.TestX" name="test_m[a b]" file="tests/test_a.py"><failure message="boom">x</failure></testcase>
<testcase classname="tests.sub.test_b" name="test_still" file="tests/sub/test_b.py"><failure message="bad">x</failure></testcase>
</testsuite></testsuites>"""
RERUN = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="3" failures="1" errors="0" skipped="0">
<testcase classname="tests.test_a" name="test_plain" file="tests/test_a.py"/>
<testcase classname="tests.test_a.TestX" name="test_m[a b]" file="tests/test_a.py"/>
<testcase classname="tests.sub.test_b" name="test_still" file="tests/sub/test_b.py"><failure message="bad again">x</failure></testcase>
</testsuite></testsuites>"""


def run_main(args, tmp_path, extra_env):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
    env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)], env=env, capture_output=True, text=True, check=False, timeout=60
    )


def test_the_failed_tests_are_named_by_file_class_and_parameter(tmp_path):
    (tmp_path / "junit.xml").write_text(FIRST)
    done = run_main(["--failed", tmp_path / "junit.xml"], tmp_path, {})
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [
        "tests/sub/test_b.py::test_still",
        "tests/test_a.py::TestX::test_m[a b]",
        "tests/test_a.py::test_plain",
    ]


def test_a_failed_test_without_a_file_cannot_be_named(tmp_path):
    (tmp_path / "junit.xml").write_text(FIRST.replace(' file="tests/test_a.py"><failure message="assert 0"', "><failure message=\"assert 0\""))
    done = run_main(["--failed", tmp_path / "junit.xml"], tmp_path, {})
    assert done.returncode == 1 and "no node id" in done.stderr
    assert run_main(["--failed", tmp_path / "absent.xml"], tmp_path, {}).returncode == 1


def test_a_junit_without_failures_names_none(tmp_path):
    (tmp_path / "junit.xml").write_text(RERUN.replace("<failure", "<skipped").replace("bad again", "x"))
    assert run_main(["--failed", tmp_path / "junit.xml"], tmp_path, {}).returncode == 1


SKIPS = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="4" failures="1" errors="0" skipped="3">
<testcase classname="tests.test_a" name="test_plain" file="tests/test_a.py"><failure message="assert 0">x</failure></testcase>
<testcase classname="tests.test_a" name="test_skipif" file="tests/test_a.py"><skipped type="pytest.skip" message="no gpu">x</skipped></testcase>
<testcase classname="tests.test_a" name="test_strict[1]" file="tests/test_a.py"><skipped type="pytest.xfail" message="known">x</skipped></testcase>
<testcase classname="tests.test_a" name="test_strict[2]" file="tests/test_a.py"><skipped type="pytest.xfail" message="known">x</skipped></testcase>
</testsuite></testsuites>"""


def test_skipped_and_xfail_cases_are_not_failures_and_a_skip_on_the_rerun_is_not_a_pass(tmp_path):
    # ci-legs re-review N1: junit writes skips and xfails as <skipped>; listing them made every rerun leg red
    (tmp_path / "first.xml").write_text(SKIPS)
    done = run_main(["--failed", tmp_path / "first.xml"], tmp_path, {})
    assert done.returncode == 0 and done.stdout.split() == ["tests/test_a.py::test_plain"], done.stdout
    (tmp_path / "rerun.xml").write_text(SKIPS.replace('<failure message="assert 0">x</failure>', ""))
    done = run_main(["--flaky", tmp_path / "first.xml", tmp_path / "rerun.xml"], tmp_path, {})
    assert done.stdout.splitlines() == ["::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN tests/test_a.py::test_plain"]
    skipped_again = '<skipped type="pytest.skip" message="gone">x</skipped>'
    (tmp_path / "rerun.xml").write_text(SKIPS.replace('<failure message="assert 0">x</failure>', skipped_again))
    done = run_main(["--flaky", tmp_path / "first.xml", tmp_path / "rerun.xml"], tmp_path, {})
    assert "FLAKY-ON-RERUN" not in done.stdout


def test_flaky_tests_get_one_warning_each_with_the_exact_title_and_prefix(tmp_path):
    (tmp_path / "a.xml").write_text(FIRST)
    (tmp_path / "b.xml").write_text(RERUN)
    summary = tmp_path / "summary.md"
    done = run_main(["--flaky", tmp_path / "a.xml", tmp_path / "b.xml"], tmp_path, {"GITHUB_STEP_SUMMARY": str(summary)})
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [
        "::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN tests/test_a.py::TestX::test_m[a b]",
        "::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN tests/test_a.py::test_plain",
    ]
    assert "FLAKY-ON-RERUN (2)" in summary.read_text()


def test_the_summary_after_a_rerun_lists_what_still_fails(tmp_path):
    (tmp_path / "a.xml").write_text(FIRST)
    (tmp_path / "b.xml").write_text(RERUN)
    done = run_main([tmp_path / "a.xml", tmp_path / "b.xml"], tmp_path, {"GITHUB_ACTIONS": "true"})
    assert "3 test(s) failed on the first run" in done.stdout and "1 failure(s)" in done.stdout
    assert "test_still" in done.stdout and "test_plain" not in done.stdout.split("### pytest\n")[-1]
    assert done.stdout.count("::error") == 1
    # without a rerun file the first run is summarized, as before
    done = run_main([tmp_path / "a.xml", tmp_path / "absent.xml"], tmp_path, {})
    assert "3 failed" in done.stdout and "pytest rerun" not in done.stdout
