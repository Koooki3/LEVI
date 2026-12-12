#!/usr/bin/env python3
"""What the maintainer's push guard would refuse in the commits BASE..HEAD, found before the merge.

    python3 scripts/history_check.py [--base origin/main] [--repo .]

The push guard reads every commit's own patch, not the net diff, so a line added and removed again is
still refused, and so is a WIP subject left in the history. Both cost a history rewrite when they are
found only at the push (a fake token in three test files on 2026-12-11; a WIP commit that held main
back for weeks). The merge tier (scripts/merge_tier.py) runs this as its `history` leg.

Rules, the same patterns as the push guard: a subject starting with WIP; an added line that looks like
a credential (a marvel0 one-time key line, "token": "t-" + 16 hex, is not one); a path that must not
be committed (.env, .state/, gold/, frozen or held-out sets, keys). A change under .github/ is only
noted: it needs a person's release at the push. Exit 0 when clean, 1 with one line per finding.
Standard library only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass

WIP_SUBJECT = re.compile(r"^WIP([(:\s]|$)", re.IGNORECASE)
SECRET_LINE = re.compile(
    r"BEGIN [A-Z ]*PRIVATE KEY|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|gh[ousr]_[A-Za-z0-9]{20,}|"
    r"AKIA[0-9A-Z]{12,}|sk-[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"(password|passwd|secret|api[_-]?key|token)[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9/+=_-]{16,}",
    re.IGNORECASE,
)
KEY_TOKEN_LINE = re.compile(r'^\s*"token":\s*"t-[0-9a-f]{16}",?\s*$')
FORBIDDEN_PATH = re.compile(
    r"(^|/)\.env($|\.)|(^|/)\.state/|(^|/)gold/|frozen|heldout|held-out|quarantine|\.deploy-keys|"
    r"(^|/)id_(rsa|dsa|ecdsa|ed25519)|\.pem$|\.key$|\.p12$|\.pfx$|(^|/)credentials?(\.|$)|(^|/)secrets?(\.|/|$)",
    re.IGNORECASE,
)
GITHUB_DIR = re.compile(r"(^|/)\.github/")
MARK = "\x1ecommit "


@dataclass(frozen=True)
class Finding:
    sha: str
    rule: str
    where: str
    fix: str

    def __str__(self) -> str:
        return f"{self.sha[:10]} {self.rule}: {self.where} -- {self.fix}"


def redact(line: str) -> str:
    return re.sub(
        r"[A-Za-z0-9/+=_-]{12,}", lambda m: m.group(0)[:4] + "...", line.strip()
    )[:120]


def scan(log: str) -> tuple[list[Finding], list[str]]:
    """Findings and .github notes from `git log -p` text made with format MARK%H%x00%s."""
    findings: list[Finding] = []
    notes: list[str] = []
    for chunk in log.split(MARK)[1:]:
        head, _, patch = chunk.partition("\n")
        sha, _, subject = head.partition("\x00")
        if WIP_SUBJECT.match(subject):
            findings.append(
                Finding(
                    sha,
                    "wip-subject",
                    subject[:80],
                    "finish the work and reword the commit before it reaches main",
                )
            )
        path = ""
        for line in patch.splitlines():
            if line.startswith("+++ "):
                path = line[6:] if line.startswith("+++ b/") else ""
                if path and FORBIDDEN_PATH.search(path):
                    findings.append(
                        Finding(
                            sha,
                            "forbidden-path",
                            path,
                            "this path is never committed; drop it",
                        )
                    )
                if path and GITHUB_DIR.search(path):
                    notes.append(
                        f"{sha[:10]} touches {path}: the push needs a person's --allow-github-dir release"
                    )
            elif (
                line.startswith("+")
                and path
                and SECRET_LINE.search(line[1:])
                and not KEY_TOKEN_LINE.match(line[1:])
            ):
                findings.append(
                    Finding(
                        sha,
                        "secret-like-line",
                        f"{path}: {redact(line[1:])}",
                        "use a short or obviously fake value (under 16 characters) and rewrite "
                        "the commit: a later commit that removes the line does not help",
                    )
                )
    return findings, notes


def history(repo: str, base: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            repo,
            "log",
            "-p",
            "--no-color",
            "--no-ext-diff",
            "--no-renames",
            f"--format={MARK}%H%x00%s",
            f"{base}..HEAD",
        ],
        check=True,
        capture_output=True,
        text=True,
        errors="replace",
    ).stdout


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--repo", default=".")
    a = ap.parse_args(argv)
    try:
        findings, notes = scan(history(a.repo, a.base))
    except subprocess.CalledProcessError as err:
        print(
            f"history_check: git log {a.base}..HEAD failed: {err.stderr.strip()}",
            file=sys.stderr,
        )
        return 2
    for note in notes:
        print("note:", note)
    for finding in findings:
        print(finding)
    print(f"history_check: {len(findings)} finding(s) in {a.base}..HEAD")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
