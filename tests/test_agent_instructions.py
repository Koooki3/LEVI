"""Agent instruction files: the reviewed inventory, byte budgets and the vendored Engineering-Infrastructure skill.

The rules live in ``.ewk.json`` (read by the vendored ``ewk.py guard`` in CI) so that prose does not have to say them:
* every agent instruction file (AGENTS.md, CLAUDE.md, SKILL.md, ...) is listed in ``instruction_files``;
* each file named in ``levi_instruction_budgets`` stays within its byte budget (a ratchet: lower it when a file shrinks);
* the vendored skill matches its ORIGIN.json and ``scripts/ei_vendor.py update`` reproduces it from a checkout.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".claude" / "skills" / "engineering-workflow"
CONF = json.loads((ROOT / ".ewk.json").read_text(encoding="utf-8"))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ewk = _load("levi_vendored_ewk", SKILL / "scripts" / "ewk.py")
ei_vendor = _load("levi_ei_vendor", ROOT / "scripts" / "ei_vendor.py")


def _tracked() -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--cached", "--others", "--exclude-standard"],
                         check=True, capture_output=True, text=True).stdout
    return [p for p in out.splitlines() if (ROOT / p).is_file()]


def _findings(files, added=None, repo_files=None, blobs=None):
    blobs = blobs or {}
    return ewk.guard_findings(
        files, added or [], CONF.get("protected_paths", []), CONF.get("local_path_re", ""),
        lambda rel: blobs.get(rel, b""),
        instruction_files=CONF["instruction_files"],
        strict_instruction_inventory=CONF.get("strict_instruction_inventory", False),
        repo_files=set(repo_files) if repo_files is not None else set(),
    )


def test_every_instruction_file_in_the_repository_is_reviewed():
    repo = _tracked()
    found = sorted(p for p in repo if ewk.is_agent_instruction_path(p))
    unlisted = sorted(set(found) - set(CONF["instruction_files"]))
    missing = sorted(p for p in CONF["instruction_files"] if not (ROOT / p).is_file())
    assert not unlisted, f"agent instruction files not in .ewk.json instruction_files: {unlisted}"
    assert not missing, f".ewk.json instruction_files lists files that do not exist: {missing}"


def test_every_listed_instruction_file_exists():
    """A deleted skill or rule file leaves no entry behind: the list is the reviewed inventory, not a wish list."""
    missing = [f for f in CONF["instruction_files"] if not (ROOT / f).exists()]
    assert not missing, f".ewk.json instruction_files lists files that do not exist: {missing} (drop the entries)"


@pytest.mark.parametrize("rel", sorted(CONF.get("levi_instruction_budgets", {})))
def test_instruction_file_stays_within_its_byte_budget(rel):
    budget = CONF["levi_instruction_budgets"][rel]
    size = (ROOT / rel).stat().st_size
    assert size <= budget, (
        f"{rel} is {size} bytes, budget {budget} (.ewk.json levi_instruction_budgets). Move enforceable rules into a "
        "test, lint or script and delete the prose; raise the budget only with the user's approval."
    )


def test_guard_rejects_an_unreviewed_instruction_file():
    fails = _findings([], repo_files=[*CONF["instruction_files"], "levi/new/AGENTS.md"])
    assert any("unreviewed agent instruction files" in what for what, _ in fails)


def test_guard_rejects_a_secret_and_a_machine_local_path_on_added_lines():
    secret = "token = ghp_" + "a" * 36
    local = "see /home/" + "alice/work/levi"
    fails = _findings(["x.py", "y.md"], added=[secret, local],
                      repo_files=CONF["instruction_files"], blobs={"x.py": b"", "y.md": b""})
    whats = " | ".join(what for what, _ in fails)
    assert "secret" in whats and "local path" in whats


@pytest.mark.parametrize("name", ["example", "someone", "leak-sample"])
def test_guard_lets_a_documented_placeholder_home_pass(name):
    """tests/test_no_machine_paths.py tells tests to use these made-up homes instead of a real one."""
    fails = _findings(["x.py"], added=["p = '/home/" + name + "/work/levi'"],
                      repo_files=CONF["instruction_files"], blobs={"x.py": b""})
    assert not any("local path" in what for what, _ in fails), fails


@pytest.mark.parametrize("home", [
    "/home/" + "marvel/", "/home/" + "examples/", "/home/" + "someone2/", "/home/" + "leak/",
    "/home/" + "someone-else/", "/home/" + "example.x/",  # a \b in place of the slash would let these pass
    "/home/" + "Example/",  # the placeholder names are lower case only
    "/Users/" + "example/",  # the placeholders are /home ones; /Users is refused as before
])
def test_guard_still_rejects_any_other_home(home):
    fails = _findings(["x.py"], added=["p = '" + home + "work/levi'"],
                      repo_files=CONF["instruction_files"], blobs={"x.py": b""})
    assert any("local path" in what for what, _ in fails), fails


def test_vendored_skill_matches_its_origin():
    origin = json.loads((SKILL / "ORIGIN.json").read_text(encoding="utf-8"))
    on_disk = {p.relative_to(SKILL).as_posix() for p in SKILL.rglob("*")
               if p.is_file() and p.name != "ORIGIN.json" and "__pycache__" not in p.parts}
    assert on_disk == set(origin["files"])
    for rel, digest in origin["files"].items():
        assert hashlib.sha256((SKILL / rel).read_bytes()).hexdigest() == digest, rel


def test_origin_names_only_commands_that_exist():
    """Every `scripts/<name>.py [sub]` that ORIGIN.json tells a maintainer to run exists, and so does its
    subcommand when the script has subcommands (2026-12-12: it named `ei_vendor.py check`, which never existed)."""
    import re

    origin = json.loads((SKILL / "ORIGIN.json").read_text(encoding="utf-8"))
    text = json.dumps({k: origin.get(k) for k in ("update", "validation")})
    named = re.findall(r"(scripts/[\w-]+\.py)(?: ([a-z][\w-]*))?", text)
    assert named, "ORIGIN.json names no script to run"
    for script, sub in named:
        assert (ROOT / script).is_file(), f"ORIGIN.json names {script}, which does not exist"
        shown = subprocess.run([sys.executable, str(ROOT / script), "--help"], capture_output=True,
                               text=True, cwd=ROOT, check=False)
        assert shown.returncode == 0, f"`{script} --help` failed: {shown.stderr[-300:]}"
        helptext = shown.stdout
        choices = re.search(r"\{([\w,-]+)\}", helptext)
        if choices and sub:
            assert sub in choices.group(1).split(","), f"ORIGIN.json names `{script} {sub}`; it has {choices.group(0)}"


def test_ei_vendor_update_reproduces_a_checkout(tmp_path):
    up = tmp_path / "up"
    kit = up / ei_vendor.UPSTREAM_DIR
    (kit / "scripts").mkdir(parents=True)
    (kit / "SKILL.md").write_text("---\nname: engineering-workflow\ndescription: x\n---\n", encoding="utf-8")
    (kit / "scripts" / "ewk.py").write_text("print('ok')\n", encoding="utf-8")
    (up / "LICENSE").write_text("Apache\n", encoding="utf-8")
    git = ["git", "-C", str(up), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    dest = tmp_path / "skill"
    origin = ei_vendor.update(up, dest)
    assert set(origin["files"]) == {"SKILL.md", "scripts/ewk.py", "LICENSE"}
    assert len(origin["upstream"]["commit"]) == 40
    (kit / "SKILL.md").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        ei_vendor.update(up, dest)


def test_every_listed_instruction_file_exists_on_disk():
    missing = [
        rel for rel in CONF.get("instruction_files", []) if not (ROOT / rel).is_file()
    ]
    assert not missing, f".ewk.json instruction_files lists missing files: {missing}"


def test_project_ei_stays_slim_without_unopened_prose_dirs():
    for absent in (
        SKILL / "references",
        SKILL / "templates",
        ROOT / ".claude" / "skills" / "skill-lifecycle",
        ROOT / ".agents" / "skills" / "skill-lifecycle",
        ROOT / "docs" / "CODEBASE_MAP.md",
        ROOT / "docs" / "CODEBASE_MAP.zh-CN.md",
        ROOT / "docs" / "SKILL_LOOM.md",
        ROOT / "docs" / "SKILL_LOOM.zh-CN.md",
    ):
        assert not absent.exists() and not absent.is_symlink(), str(absent)


def test_ei_vendor_update_preserves_slim_skill_and_prunes_prose_dirs(tmp_path):
    up = tmp_path / "up"
    kit = up / ei_vendor.UPSTREAM_DIR
    (kit / "scripts").mkdir(parents=True)
    (kit / "references").mkdir(parents=True)
    (kit / "templates").mkdir(parents=True)
    (kit / "SKILL.md").write_text("---\nname: engineering-workflow\ndescription: big\n---\n" + "x" * 2000, encoding="utf-8")
    (kit / "references" / "workflow.md").write_text("prose\n", encoding="utf-8")
    (kit / "templates" / "task-card.md").write_text("tpl\n", encoding="utf-8")
    (kit / "scripts" / "ewk.py").write_text("print('ok')\n", encoding="utf-8")
    (up / "LICENSE").write_text("Apache\n", encoding="utf-8")
    git = ["git", "-C", str(up), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    dest = tmp_path / "skill"
    dest.mkdir()
    slim = "---\nname: engineering-workflow\ndescription: slim\n---\n"
    (dest / "SKILL.md").write_text(slim, encoding="utf-8")
    origin = ei_vendor.update(up, dest)
    assert set(origin["files"]) == {"SKILL.md", "scripts/ewk.py", "LICENSE"}
    assert (dest / "SKILL.md").read_text(encoding="utf-8") == slim
    assert not (dest / "references").exists() and not (dest / "templates").exists()


def test_guard_rejects_missing_listed_instruction_file():
    subset = [f for f in CONF["instruction_files"] if f != "CLAUDE.md"]
    fails = _findings([], repo_files=subset)
    assert any("missing files" in what and "CLAUDE.md" in what for what, _ in fails)


@pytest.mark.parametrize("script", ["ewk.py", "lifecycle.py", "contrast.py", "review_bundle.py"])
def test_vendored_ei_scripts_cli_help(script):
    done = subprocess.run(
        [sys.executable, str(SKILL / "scripts" / script), "--help"],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )
    assert done.returncode == 0, f"{script} --help failed: {done.stderr[-300:]}"
