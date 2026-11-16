"""Producer declarations retain the unknown/claim/measurement distinction."""

from copy import deepcopy

import pytest

from levi.automatic import recorded_providers as providers
from levi.automatic import recorded_sequence as sequence


def inputs():
    return {
        "context": {
            "episode_id": "fixture",
            "observation_id": "fixture:1",
            "frame_index": 1,
            "captured_ms": 1000,
            "target_object_id": None,
            "calibration_version": None,
            "policy_epoch": None,
        },
        "csv_row_index_zero_based": 0,
        "measurements": {
            "measured_gripper_width_m": 0.08,
            "last_gripper_command": "open",
        },
    }, {"source_hashes": {"gripper_state.csv": "a" * 64}}


def test_open_aperture_and_command_do_not_prove_empty_open_closed_or_holding():
    frame, episode = inputs()
    provider = providers.RecordedMeasurementProvider()
    bundle, typed = sequence._provider_evidence(provider, frame, episode, {})
    assert typed == ()
    assert all(item["value"] is None and item["reason"] for item in bundle["facts"])
    assert bundle["context"] == frame["context"]
    assert bundle["context"]["target_object_id"] is None
    assert bundle["physical_allowed"] is bundle["model_proposal_allowed"] is False


@pytest.mark.parametrize(
    "change",
    ["context", "duplicate", "missing", "bare_true", "false_independence", "execution"],
)
def test_invalid_or_unbound_provider_claims_are_rejected(change):
    frame, episode = inputs()

    class Invalid(providers.RecordedMeasurementProvider):
        def provide(self, frame, *, episode):
            result = deepcopy(super().provide(frame, episode=episode))
            if change == "context":
                result["context"]["observation_id"] = "other"
            elif change == "duplicate":
                result["facts"].append(result["facts"][0])
            elif change == "missing":
                result["facts"].pop()
            elif change == "bare_true":
                result["facts"][0]["value"] = True
            elif change == "false_independence":
                result["facts"][0]["independently_verified"] = True
            else:
                result["physical_allowed"] = True
            return result

    with pytest.raises(ValueError):
        sequence._provider_evidence(Invalid(), frame, episode, {})


def test_provider_cannot_mutate_bound_measurement_context():
    frame, episode = inputs()

    class Mutating(providers.RecordedMeasurementProvider):
        def provide(self, frame, *, episode):
            frame["context"]["target_object_id"] = "invented"
            return super().provide(frame, episode=episode)

    with pytest.raises(ValueError, match="context"):
        sequence._provider_evidence(Mutating(), frame, episode, {})
    assert frame["context"]["target_object_id"] is None


def test_review_proof_cannot_replace_an_existing_input_digest(tmp_path):
    frame, episode = inputs()
    frame["context"].update(target_object_id="declared-fixture-object", policy_epoch=2)
    proof = tmp_path / "proof.json"
    proof.write_text('{"fixture_only":true}')

    class ConflictingProof(providers.RecordedMeasurementProvider):
        proof_root = tmp_path

        def provide(self, frame, *, episode):
            bundle = super().provide(frame, episode=episode)
            bundle["facts"][0].update(
                value=True,
                review_claimed=True,
                proof_bindings=[
                    {"path": "proof.json", "sha256": sequence.replay.sha256(proof)}
                ],
            )
            return bundle

    bindings = {proof.resolve(): "0" * 64}
    with pytest.raises(ValueError, match="conflicts with original input"):
        sequence._provider_evidence(ConflictingProof(), frame, episode, bindings)
    assert bindings[proof.resolve()] == "0" * 64
