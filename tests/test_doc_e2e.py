# Doc-driven end-to-end test harness for fenced blocks marked <!-- levi:e2e --> (DOC-E2E-1212).
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import scaled, with_netguard

ROOT = Path(__file__).resolve().parent.parent
MARKER_RE = re.compile(r"^<!--\s*levi:e2e(?:\s+(.*?))?\s*-->$")
FENCE_OPEN_RE = re.compile(r"^(`{3,})(sh|bash)\s*$")
ROBOT_PORT_RE = re.compile(r"(?<!\d)(?:5000|5001|5100|7470|8000|8010)(?!\d)|10\.42\.0\.157")
ROS_RE = re.compile(r"\bros2\b|\bROS_DOMAIN_ID\b|/opt/ros\b|\bfranka_control\b")


@dataclass(frozen=True)
class E2EBlock:
    file: str
    line: int
    requires: tuple[str, ...]
    script: str


def _parse_requires(attrs: str) -> tuple[str, ...]:
    out: list[str] = []
    for tok in attrs.split():
        key, sep, val = tok.partition("=")
        if sep and key == "requires":
            out.extend(x for x in val.split(",") if x)
    return tuple(out)


def _read_fenced(lines: list[str], start: int, fence: str) -> tuple[str, int]:
    body: list[str] = []
    j = start
    while j < len(lines):
        if lines[j].strip() == fence:
            return "\n".join(body) + "\n", j + 1
        body.append(lines[j])
        j += 1
    raise ValueError(f"unclosed fenced block opened at line {start}")


def extract_e2e_blocks(path: Path, rel_name: str) -> list[E2EBlock]:
    lines = path.read_text(encoding="utf-8").splitlines()
    blocks: list[E2EBlock] = []
    i, n = 0, len(lines)
    in_fence = ""
    while i < n:
        stripped = lines[i].strip()
        if in_fence:
            if stripped == in_fence:
                in_fence = ""
            i += 1
            continue
        if stripped.startswith("```"):
            in_fence = stripped[:len(stripped) - len(stripped.lstrip("`"))]
            i += 1
            continue
        m = MARKER_RE.fullmatch(stripped)
        if not m:
            i += 1
            continue
        requires = _parse_requires(m.group(1) or "")
        k = i + 1
        while k < n and not lines[k].strip():
            k += 1
        open_m = FENCE_OPEN_RE.fullmatch(lines[k].strip()) if k < n else None
        if not open_m:
            raise ValueError(f"{rel_name}:{i + 1}: <!-- levi:e2e --> must precede a sh/bash code block")
        script, i = _read_fenced(lines, k + 1, open_m.group(1))
        blocks.append(E2EBlock(rel_name, k + 1, requires, script))
    return blocks


def discover_doc_blocks(root: Path) -> list[E2EBlock]:
    candidates = [root / "INSTALL.md", root / "INSTALL.zh-CN.md", *sorted((root / "docs").glob("*.md"))]
    blocks: list[E2EBlock] = []
    for path in candidates:
        if path.is_file():
            blocks.extend(extract_e2e_blocks(path, str(path.relative_to(root))))
    return blocks


def check_block_safety(block: E2EBlock) -> list[str]:
    problems: list[str] = []
    if ROBOT_PORT_RE.search(block.script):
        problems.append(f"{block.file}:{block.line}: block names a robot port or arm address")
    if ROS_RE.search(block.script):
        problems.append(f"{block.file}:{block.line}: block names ROS or franka_control")
    return problems


def _init_scratch_repo(repo_dir: Path) -> tuple[str, str]:
    (repo_dir / "levi").mkdir(parents=True)
    (repo_dir / "levi" / "__init__.py").write_text("", encoding="utf-8")
    (repo_dir / "scripts").mkdir()
    (repo_dir / "scripts" / "value.py").write_text("VALUE = 1\n", encoding="utf-8")

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-c", "core.hooksPath=/dev/null",
             "-C", str(repo_dir), *args],
            check=True, capture_output=True, text=True,
        )
        return done.stdout.strip()

    git("init", "-q")
    shas: list[str] = []
    for val in ("2", "1"):
        (repo_dir / "value.txt").write_text(val, encoding="utf-8")
        git("add", "-A")
        git("commit", "-q", "-m", val)
        shas.append(git("rev-parse", "HEAD"))
    return shas[0], shas[1]


def _make_scratch_env(base_dir: Path, short_ws: Path) -> dict[str, str]:
    home = base_dir / "home"
    ri_home = base_dir / "ri"
    bin_dir = base_dir / "bin"
    repo_dir = base_dir / "repo"
    for d in (home, ri_home, bin_dir):
        d.mkdir(parents=True, exist_ok=True)
    wrapper = f"#!/bin/sh\nexec \"{sys.executable}\" \"$@\"\n"
    for name in ("python", "python3"):
        shim = bin_dir / name
        shim.write_text(wrapper, encoding="utf-8")
        shim.chmod(0o755)
    base_sha, cand_sha = _init_scratch_repo(repo_dir)
    log_file = base_dir / "attest.log"
    log_file.write_text("ok\n", encoding="utf-8")
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    env["HOME"] = str(home)
    env["LEVI_RI_HOME"] = str(ri_home)
    env["LEVI_WORKSPACE"] = str(short_ws)
    env["LEVI_CPU_ONLY"] = "1"
    env["LEVI_E2E_REPO"] = str(repo_dir)
    env["LEVI_E2E_BASE"] = base_sha
    env["LEVI_E2E_CAND"] = cand_sha
    env["LEVI_E2E_LOG"] = str(log_file)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    env["PYTHONPATH"] = with_netguard(env.get("PYTHONPATH", ""))
    return env


def run_e2e_block(block: E2EBlock, root: Path, tmp_dir: Path) -> subprocess.CompletedProcess[str]:
    unsafe = check_block_safety(block)
    if unsafe:
        raise AssertionError("; ".join(unsafe))
    short_ws = Path(tempfile.mkdtemp(prefix="levi-e2e-"))
    try:
        env = _make_scratch_env(tmp_dir, short_ws)
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", block.script],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=scaled(120),
        )
    finally:
        shutil.rmtree(short_ws, ignore_errors=True)


DOC_BLOCKS = discover_doc_blocks(ROOT)


def test_doc_e2e_covers_install_and_research_workflow():
    files = {b.file for b in DOC_BLOCKS}
    assert "INSTALL.md" in files
    assert "docs/RESEARCH_WORKFLOW.md" in files


@pytest.mark.parametrize("block", DOC_BLOCKS, ids=lambda b: f"{b.file}:{b.line}")
def test_documented_e2e_block_succeeds(block: E2EBlock, tmp_path: Path):
    if "ri" in block.requires and importlib.util.find_spec("ri") is None:
        pytest.skip("research dependency group (ri) is not installed")
    done = run_e2e_block(block, ROOT, tmp_path)
    assert done.returncode == 0, f"{block.file}:{block.line} exited {done.returncode}\nstdout:\n{done.stdout}\nstderr:\n{done.stderr}"


@pytest.mark.parametrize(
    "snippet",
    [
        "curl http://127.0.0.1:5000/getstate",
        "curl http://127.0.0.1:5001/health",
        "curl http://127.0.0.1:5100/health",
        "curl http://127.0.0.1:7470/health",
        "curl http://127.0.0.1:8000/health",
        "curl http://127.0.0.1:8010/health",
        "curl https://10.42.0.157/desk/",
        "ros2 topic list",
        "ROS_DOMAIN_ID=17 echo hi",
        "source /opt/ros/jazzy/setup.bash",
        "ls ~/work/franka_control",
    ],
)
def test_doc_e2e_refuses_robot_ports_and_ros(snippet: str, tmp_path: Path):
    marker = tmp_path / "should_not_exist"
    block = E2EBlock("docs/fake.md", 1, (), f"touch {marker}\n{snippet}\n")
    with pytest.raises(AssertionError):
        run_e2e_block(block, ROOT, tmp_path)
    assert not marker.exists()


def test_doc_e2e_fails_when_doc_edit_breaks_a_command(tmp_path: Path):
    doc = tmp_path / "BROKEN.md"
    doc.write_text(
        "# Broken\n\n<!-- levi:e2e -->\n```sh\npython -m levi.cli nonexistent-subcommand-xyz\n```\n",
        encoding="utf-8",
    )
    blocks = extract_e2e_blocks(doc, "BROKEN.md")
    assert len(blocks) == 1
    done = run_e2e_block(blocks[0], ROOT, tmp_path / "run")
    assert done.returncode != 0


def test_doc_e2e_refuses_dangling_marker(tmp_path: Path):
    doc = tmp_path / "DANGLING.md"
    doc.write_text("# Bad\n\n<!-- levi:e2e -->\nplain text, not a code block\n", encoding="utf-8")
    with pytest.raises(ValueError):
        extract_e2e_blocks(doc, "DANGLING.md")
