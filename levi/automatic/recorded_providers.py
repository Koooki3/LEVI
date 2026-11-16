"""File evidence contracts for historical measurements, without device access.

Numbers and facts are separate. The default provider preserves measured aperture,
pose and source bindings, but never classifies emptiness, contact or holding.
An implementation of this interface is a producer, not a truth authenticator.
"""

from __future__ import annotations

from typing import Protocol

from . import regrasp_gate as gate

SCHEMA = "levi.reset_recorded_evidence.v1"


class EvidenceProvider(Protocol):
    """Read saved artifacts only; never execute actions or query live services.

    Return a JSON-safe envelope in ``SCHEMA`` with ``context`` exactly matching
    the supplied frame context and one entry for every gate fact. Each fact has
    ``fact``, ``value``, ``method``, ``reason`` and ``provenance``. Non-null
    claims also require ``review_claimed=True`` and a nonempty
    ``proof_bindings`` list of {path, sha256}; the sequence builder verifies the
    files. ``review_claimed`` is an unverified external declaration. These
    bindings attest bytes, not authorship or scientific validity. Every returned
    fact must retain ``independently_verified=False``.
    Producers must not derive empty/holding facts from aperture or commands.
    """

    def provide(self, frame: dict, *, episode: dict) -> dict: ...


MISSING_REASONS = {
    "empty_verified": "independent_empty_fingers_and_target_identity_evidence_missing",
    "open_measured": "reviewed_aperture_classification_threshold_missing",
    "closed_measured": "reviewed_closure_and_partial_closure_classification_missing",
    "approach_verified": "validated_camera_robot_tcp_and_grasp_geometry_missing",
    "at_grasp_pose": "independent_target_grasp_pose_and_calibration_missing",
    "holding_verified": "independent_post_lift_target_following_evidence_missing",
}


class RecordedMeasurementProvider:
    """Expose only facts justified by existing file measurements: all unknown.

    This is intentionally useful without any fact classification: the sequence
    retains all measured numbers and the exact reason each decision is unknown.
    A known commanded state is never relabelled as a measured or visual fact.
    """

    def provide(self, frame: dict, *, episode: dict) -> dict:
        context = frame["context"]
        sources = episode["source_hashes"]
        return {
            "schema": SCHEMA,
            "provider": "original_recorded_measurements_without_classification",
            "context": dict(context),
            "facts": [
                {
                    "fact": name,
                    "value": None,
                    "method": gate.FACT_METHODS[name],
                    "reason": MISSING_REASONS[name],
                    "provenance": {
                        "source_hashes": dict(sources),
                        "csv_row_index_zero_based": frame["csv_row_index_zero_based"],
                        "observation_id": context["observation_id"],
                    },
                    "independently_verified": False,
                    "review_claimed": False,
                    "proof_bindings": [],
                }
                for name in gate.FACT_NAMES
            ],
            "independently_verified": False,
            "physical_allowed": False,
            "model_proposal_allowed": False,
        }
