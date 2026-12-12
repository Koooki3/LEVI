"""scripts/history_check.py finds, before the merge, what the push guard would refuse at the push.

The credential-like values are built at run time: written out here they would be refused themselves
(2026-12-11: a fake UI token in three test files forced a history rewrite).
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import history_check as hc

FAKE = "A1b2" * 5  # 20 characters: long enough to look like a credential
SECRET = "tok" + "en = " + repr(FAKE)
KEY_LINE = '  "tok' + 'en": "t-' + "0123456789abcdef" + '",'


def log(*commits: tuple[str, str, list[str]]) -> str:
    """`git log -p` text in history_check's format: (subject, path, added lines) per commit."""
    out = []
    for i, (subject, path, added) in enumerate(commits):
        out.append(f"{hc.MARK}{i:040x}\x00{subject}\n")
        out.append(
            f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n"
        )
        out.extend(f"+{line}\n" for line in added)
    return "".join(out)


def rules(text: str) -> list[str]:
    return [f.rule for f in hc.scan(text)[0]]


def test_clean_history_has_no_finding():
    assert rules(log(("fix(x): a change", "levi/x.py", ["value = 1"]))) == []


def test_a_wip_subject_is_found_in_any_spelling():
    for subject in ("WIP(not reviewed): x", "wip: x", "WIP x", "WIP"):
        assert rules(log((subject, "a.py", []))) == ["wip-subject"], subject
    assert rules(log(("wipe the cache", "a.py", []))) == []


def test_a_credential_like_added_line_is_found_and_redacted():
    findings, _ = hc.scan(log(("test: fake", "tests/t.py", [SECRET])))
    assert [f.rule for f in findings] == ["secret-like-line"]
    assert FAKE not in str(findings[0]), "the value itself must not be printed"


def test_a_short_fake_value_and_a_marvel0_key_line_pass():
    assert (
        rules(log(("test: fake", "tests/t.py", ["tok" + "en = 'test-ui'", KEY_LINE])))
        == []
    )


def test_every_commit_counts_not_the_net_diff():
    removed_later = log(
        ("test: add", "tests/t.py", [SECRET]),
        ("test: remove it again", "tests/t.py", []),
    )
    assert rules(removed_later) == ["secret-like-line"]


def test_forbidden_paths_fail_and_github_is_only_noted():
    for path in (
        ".env",
        "levi/.state/x.json",
        "gold/a.json",
        "data/heldout/x",
        "deploy/id_ed25519",
    ):
        assert rules(log(("chore: x", path, []))) == ["forbidden-path"], path
    findings, notes = hc.scan(
        log(("ci: x", ".github/workflows/test.yml", ["on: push"]))
    )
    assert findings == [] and len(notes) == 1


def test_the_command_reads_a_real_range(tmp_path):
    def git(*args):
        subprocess.run(
            ["git", "-C", str(tmp_path), *args],
            check=True,
            capture_output=True,
            env={
                "GIT_AUTHOR_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@example.invalid",
                "PATH": "/usr/bin:/bin",
                "HOME": str(tmp_path),
            },
        )

    git("init", "-q", "-b", "main")
    (tmp_path / "a.txt").write_text("a\n")
    git("add", "a.txt")
    git("commit", "-q", "-m", "base")
    git("branch", "base")
    (tmp_path / "b.txt").write_text(SECRET + "\n")
    git("add", "b.txt")
    git("commit", "-q", "-m", "WIP: b")
    assert hc.main(["--repo", str(tmp_path), "--base", "base"]) == 1
    git("checkout", "-q", "base")
    assert hc.main(["--repo", str(tmp_path), "--base", "base"]) == 0
    assert hc.main(["--repo", str(tmp_path), "--base", "no-such-ref"]) == 2
