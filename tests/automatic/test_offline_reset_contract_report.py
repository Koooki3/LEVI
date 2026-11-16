"""Offline report publication preserves sources and partial failure evidence."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).parents[2]
spec = importlib.util.spec_from_file_location(
    "offline_reset_contract_cli", ROOT / "scripts/offline_reset_contract.py"
)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


@pytest.fixture
def review():
    return json.loads(
        (
            ROOT / "src/components/marvel0/__tests__/reset-harness-review.sample.json"
        ).read_text()
    )


def test_publish_is_fixed_local_data_and_does_not_replace_previous_report(
    tmp_path, review
):
    target = cli.publish_review(tmp_path, review)
    before = (target / "review.json").read_bytes()
    with pytest.raises(FileExistsError):
        cli.publish_review(tmp_path, review)
    assert (target / "review.json").read_bytes() == before
    assert json.loads(before)["physical_execution"] is False


def test_publish_rejects_symlink_and_live_document_before_creation(tmp_path, review):
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "link"
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic links"):
        cli.publish_review(link, review)
    review["physical_execution"] = True
    with pytest.raises(ValueError):
        cli.publish_review(outside, review)
    assert not list(outside.iterdir())


@pytest.mark.parametrize("published", [False, True])
def test_source_output_overlap_is_rejected_before_any_write(
    tmp_path, monkeypatch, published
):
    source = tmp_path / "recording"
    source.mkdir()
    manifest = tmp_path / "samples.json"
    manifest.write_text(json.dumps({"samples": [{"source": str(source)}]}))
    output = tmp_path / "new_report" if published else source / "new_report"
    args = ["--samples", str(manifest), "--output", str(output)]
    if published:
        args += ["--publish-workspace", str(source / "workspace")]
    monkeypatch.setattr(
        cli,
        "build_recorded_sequence",
        lambda *a, **k: pytest.fail("must reject before source decoding"),
    )
    with pytest.raises(ValueError, match="disjoint"):
        cli.main(args)
    assert not output.exists()
    assert not list(source.iterdir())


def test_worker_failure_retains_failed_receipt_and_measurements(tmp_path, monkeypatch):
    from levi.automatic import offline_policy_contract

    source = tmp_path / "recording"
    source.mkdir()
    manifest = tmp_path / "samples.json"
    manifest.write_text(json.dumps({"samples": [{"source": str(source)}]}))
    output = tmp_path / "report"
    monkeypatch.setattr(
        cli, "build_recorded_sequence", lambda *a, **k: {"physical_execution": False}
    )
    monkeypatch.setattr(offline_policy_contract, "SCENARIOS", ("normal",))
    monkeypatch.setattr(
        cli.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=9)
    )
    with pytest.raises(RuntimeError, match="worker failed"):
        cli.main(["--samples", str(manifest), "--output", str(output), "--contracts"])
    assert json.loads((output / "completion.json").read_text()) == {
        "generated": False,
        "physical_execution": False,
        "contract_status": "fail",
        "failed_scenario": "normal",
        "error_type": "RuntimeError",
        "completed_scenarios": [],
    }
    assert (output / "sequence.json").is_file()
    assert not (output / "review.json").exists()
