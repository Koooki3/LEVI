"""Proof-byte integrity and identity binding do not independently verify facts."""

import copy
import json

import pytest

from levi.automatic import recorded_evidence as evidence
from levi.automatic import regrasp_gate as gate
from levi.automatic.policy_audit import recorded_audit
from levi.automatic.policy_replay import sha256


@pytest.fixture
def sample(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    csv_path = source / "gripper_state.csv"
    csv_path.write_text(
        "frame_index,timestamp_sec,gripper_width\n"
        "1,123.1,0.084028512\n2,123.2,0.084028512\n"
        "3,123.3,0.084028512\n4,123.4,0.084028512\n"
    )
    return {
        "sample_id": "saved_1",
        "target_object_id": "declared_object_1",
        "frame_index": 4,
        "recorded_wall_time_s": 123.4,
        "npz_sha256": "a" * 64,
        "measured_gripper_width_m": 0.084028512,
        "measured_gripper_open_fraction": 1.0000000050122366,
        "source": str(source),
        "source_hashes": {"gripper_state.csv": sha256(csv_path)},
    }


def write_sidecar(tmp_path, sample, *, name="empty_verified", value=True):
    proof = tmp_path / "review.json"
    proof.write_text('{"review":"external statement only"}')
    doc = {
        "schema": evidence.SCHEMA,
        "entries": [
            {
                "context": evidence.context_for_sample(sample),
                "facts": [
                    {
                        "fact": name,
                        "value": value,
                        "method": gate.FACT_METHODS[name],
                        "proof": {"path": proof.name, "sha256": sha256(proof)},
                    }
                ],
            }
        ],
    }
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(doc))
    return path, doc


def test_numeric_measurement_is_typed_unknown_without_hardware_threshold(sample):
    obs, audit = evidence.observation_for_sample({"seed": 17}, sample)
    resolved = gate.resolve_gate_evidence(obs, now_ms=obs.captured_ms)
    assert len(obs.facts) == 2
    assert all(isinstance(fact, gate.FactEvidence) for fact in obs.facts)
    assert not resolved["errors"]
    assert all(value is None for value in resolved["values"].values())
    assert (
        audit["automatic_measurement"]["measured_gripper_open_fraction"]
        == 1.0000000050122366
    )
    assert audit["automatic_measurement"]["classification_threshold"] is None
    assert audit["independently_verified"] is False
    assert audit["physical_allowed"] is False
    assert audit["model_proposal_allowed"] is False


@pytest.mark.parametrize("target", [None, "", "   "])
def test_missing_target_preserves_raw_measurement_without_object_identity(
    sample, target
):
    if target is None:
        sample.pop("target_object_id")
    else:
        sample["target_object_id"] = target
    observation, audit = evidence.observation_for_sample({"seed": 17}, sample)
    assert audit["context"]["target_identity_basis"] == "sample_scoped_unknown"
    assert audit["context"]["target_object_id"] == sample["sample_id"]
    resolved = gate.resolve_gate_evidence(observation, now_ms=observation.captured_ms)
    assert not resolved["errors"]
    assert all(value is None for value in resolved["values"].values())


@pytest.mark.parametrize("name", gate.FACT_NAMES)
def test_all_external_facts_require_explicit_sample_target(tmp_path, sample, name):
    sample.pop("target_object_id")
    path, _ = write_sidecar(tmp_path, sample, name=name)
    with pytest.raises(ValueError, match="explicit sample target_object_id"):
        evidence.RecordedEvidence(path, [sample])


def test_bound_external_claim_is_consumed_without_fake_feedback(tmp_path, sample):
    path, _ = write_sidecar(tmp_path, sample)
    provider = evidence.RecordedEvidence(path, [sample])
    record = {"seed": 17, "actions": [[0.0] * 7] * 10}
    result = recorded_audit(record, sample, evidence=provider)
    assert len(result["decisions"]) == 10
    for decision in result["decisions"]:
        assert decision["status"] == "request"
        assert decision["required_skill"] == "open_gripper"
        assert decision["phase"] == "open"
        assert decision["physical_allowed"] is False
        assert decision["model_proposal_allowed"] is False
        assert decision["evidence"]["holding_verified"] is None
        assert (
            decision["evidence"]["fact_resolution"]["independently_verified"] is False
        )
    assert "empty_verified" not in result["missing_facts"]
    assert "approach_verified" in result["missing_facts"]
    claim = result["recorded_evidence"]["external_review_claims"][0]
    assert claim["origin"] == "external_review_claim"
    assert claim["independently_verified"] is False
    assert (
        result["recorded_evidence"]["context"]["target_identity_basis"]
        == "provided_target"
    )


def test_conflicting_external_aperture_claims_block_complete_envelope(tmp_path, sample):
    path, doc = write_sidecar(tmp_path, sample, name="open_measured")
    claim = copy.deepcopy(doc["entries"][0]["facts"][0])
    claim["fact"] = "closed_measured"
    doc["entries"][0]["facts"].append(claim)
    path.write_text(json.dumps(doc))
    provider = evidence.RecordedEvidence(path, [sample])
    result = recorded_audit(
        {"seed": 17, "actions": [[0.0] * 7] * 10}, sample, evidence=provider
    )
    for decision in result["decisions"]:
        assert decision["status"] == "blocked"
        assert decision["reason"] == "fact_evidence_invalid"
        assert decision["physical_allowed"] is False
        assert decision["model_proposal_allowed"] is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("sample_id", "foreign"),
        ("target_object_id", "foreign"),
        ("observation_id", "foreign"),
        ("frame_index", 5),
        ("captured_ms", 123401),
        ("policy_epoch", 2),
        ("calibration_version", "foreign"),
        ("source", "synthetic_measurement"),
        ("npz_sha256", "b" * 64),
        ("sample_sha256", "b" * 64),
        ("policy_epoch", True),
        ("frame_index", 4.0),
    ],
)
def test_sidecar_rejects_foreign_context(tmp_path, sample, field, value):
    path, doc = write_sidecar(tmp_path, sample)
    doc["entries"][0]["context"][field] = value
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="identity mismatch"):
        evidence.RecordedEvidence(path, [sample])


@pytest.mark.parametrize("value", [1, 0, "true", float("nan"), [], {}])
def test_claim_requires_strict_bool_or_null(tmp_path, sample, value):
    path, _ = write_sidecar(tmp_path, sample, value=value)
    with pytest.raises(ValueError, match="strict bool"):
        evidence.RecordedEvidence(path, [sample])


@pytest.mark.parametrize(
    "field",
    [
        "recorded_wall_time_s",
        "measured_gripper_width_m",
        "measured_gripper_open_fraction",
    ],
)
@pytest.mark.parametrize("value", [True, float("inf"), float("nan"), "1.0"])
def test_measurements_require_finite_nonboolean_numbers(sample, field, value):
    sample[field] = value
    with pytest.raises(ValueError, match="finite"):
        evidence.observation_for_sample({"seed": 17}, sample)


@pytest.mark.parametrize("level", ["root", "entry", "context", "fact", "proof"])
def test_unknown_fields_cannot_claim_independent_verification(tmp_path, sample, level):
    path, doc = write_sidecar(tmp_path, sample)
    entry = doc["entries"][0]
    target = {
        "root": doc,
        "entry": entry,
        "context": entry["context"],
        "fact": entry["facts"][0],
        "proof": entry["facts"][0]["proof"],
    }[level]
    target["independently_verified"] = True
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        evidence.RecordedEvidence(path, [sample])


@pytest.mark.parametrize("kind", ["sample", "fact", "json_field"])
def test_duplicate_evidence_is_rejected(tmp_path, sample, kind):
    path, doc = write_sidecar(tmp_path, sample)
    if kind == "sample":
        doc["entries"].append(copy.deepcopy(doc["entries"][0]))
    elif kind == "fact":
        doc["entries"][0]["facts"] *= 2
    path.write_text(json.dumps(doc))
    if kind == "json_field":
        path.write_text(
            path.read_text().replace('"value": true', '"value": true, "value": false')
        )
    with pytest.raises(ValueError, match="duplicate"):
        evidence.RecordedEvidence(path, [sample])


@pytest.mark.parametrize(
    "relative",
    [
        "../review.json",
        "/tmp/review.json",
        "a/../review.json",
        "./review.json",
        "a\\review.json",
    ],
)
def test_proof_paths_are_canonical_relative(tmp_path, sample, relative):
    path, doc = write_sidecar(tmp_path, sample)
    doc["entries"][0]["facts"][0]["proof"]["path"] = relative
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="relative path"):
        evidence.RecordedEvidence(path, [sample])


def test_escaping_symlink_rejected_before_reading_proof(tmp_path, sample):
    evidence_dir = tmp_path / "claims"
    evidence_dir.mkdir()
    path, doc = write_sidecar(evidence_dir, sample)
    outside = tmp_path / "outside.json"
    outside.write_text("outside")
    (evidence_dir / "escaped.json").symlink_to(outside)
    doc["entries"][0]["facts"][0]["proof"]["path"] = "escaped.json"
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="escapes"):
        evidence.RecordedEvidence(path, [sample])


def test_tampered_proof_and_later_sidecar_changes_rejected(tmp_path, sample):
    path, _ = write_sidecar(tmp_path, sample)
    provider = evidence.RecordedEvidence(path, [sample])
    (tmp_path / "review.json").write_text("changed")
    with pytest.raises(ValueError, match="changed"):
        evidence.observation_for_sample({"seed": 17}, sample, provider)
    with pytest.raises(ValueError, match="hash mismatch"):
        evidence.RecordedEvidence(path, [sample])
    path, _ = write_sidecar(tmp_path, sample)
    provider = evidence.RecordedEvidence(path, [sample])
    path.write_text(path.read_text() + " ")
    with pytest.raises(ValueError, match="changed"):
        provider.verify_unchanged()


def test_geometry_cannot_introduce_its_own_calibration(tmp_path, sample):
    path, _ = write_sidecar(tmp_path, sample, name="approach_verified")
    with pytest.raises(ValueError, match="sample calibration"):
        evidence.RecordedEvidence(path, [sample])


def test_sample_bound_calibration_accepts_only_unverified_geometry_claim(
    tmp_path, sample
):
    sample["calibration_version"] = "saved-calibration-1"
    path, _ = write_sidecar(tmp_path, sample, name="approach_verified")
    provider = evidence.RecordedEvidence(path, [sample])
    obs, _ = evidence.observation_for_sample({"seed": 17}, sample, provider)
    result = gate.resolve_gate_evidence(obs, now_ms=obs.captured_ms)
    assert not result["errors"]
    assert result["values"]["approach_verified"] is True
    assert result["independently_verified"] is False


@pytest.mark.parametrize("change", ["width", "timestamp", "row", "csv_hash", "missing"])
def test_automatic_measurement_requires_matching_original_csv(sample, change):
    from pathlib import Path

    csv_path = Path(sample["source"]) / "gripper_state.csv"
    if change == "width":
        sample["measured_gripper_width_m"] += 0.01
    elif change == "timestamp":
        sample["recorded_wall_time_s"] += 0.01
    elif change == "row":
        sample["csv_row_index_zero_based"] = 1
    elif change == "csv_hash":
        csv_path.write_text(csv_path.read_text().replace("0.084028512", "0.01"))
    else:
        csv_path.unlink()
    with pytest.raises(ValueError, match="CSV"):
        evidence.observation_for_sample({"seed": 17}, sample)
