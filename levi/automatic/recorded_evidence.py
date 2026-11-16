"""File-only recorded measurements and explicitly unverified review claims.

No aperture threshold is chosen here. A measurement is numeric evidence, not
proof of empty fingers, contact, holding, or calibrated grasp geometry. Proof
hashes authenticate bytes only; they do not authenticate a reviewer or truth.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from dataclasses import asdict
from pathlib import Path

from . import regrasp_gate as gate
from .policy_replay import sha256

SCHEMA = "levi.reset_policy.recorded_evidence.v1"
CONTEXT_KEYS = frozenset(
    {
        "sample_id",
        "target_object_id",
        "target_identity_basis",
        "observation_id",
        "frame_index",
        "captured_ms",
        "policy_epoch",
        "calibration_version",
        "source",
        "npz_sha256",
        "sample_sha256",
    }
)


def _identity(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 256


def _finite(value, name):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"invalid finite recorded measurement: {name}")
    return value


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)


def context_for_sample(sample):
    """Expected bindings come from the hash-bound sample, never the sidecar."""
    sample_id = sample["sample_id"]
    frame = sample["frame_index"]
    time_s = _finite(sample["recorded_wall_time_s"], "recorded_wall_time_s")
    supplied_target = sample.get("target_object_id")
    provided_target = _identity(supplied_target)
    target = supplied_target if provided_target else sample_id
    calibration = sample.get("calibration_version")
    epoch = sample.get("policy_epoch", 1)
    if (
        not _identity(sample_id)
        or not _identity(target)
        or (supplied_target is not None and not isinstance(supplied_target, str))
        or type(frame) is not int
        or frame < 1
        or time_s < 0
        or type(epoch) is not int
        or epoch < 1
        or (calibration is not None and not _identity(calibration))
        or not _digest(sample["npz_sha256"])
    ):
        raise ValueError("invalid recorded sample evidence context")
    captured_ms = round(_finite(time_s * 1000, "captured_ms"))
    sample_digest = hashlib.sha256(
        json.dumps(
            sample, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    return {
        "sample_id": sample_id,
        "target_object_id": target,
        "target_identity_basis": "provided_target"
        if provided_target
        else "sample_scoped_unknown",
        "observation_id": f"{sample_id}:frame:{frame}",
        "frame_index": frame,
        "captured_ms": captured_ms,
        "policy_epoch": epoch,
        "calibration_version": calibration,
        "source": "recorded_measurement",
        "npz_sha256": sample["npz_sha256"],
        "sample_sha256": sample_digest,
    }


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate recorded evidence field: {key}")
        result[key] = value
    return result


def _proof_path(root, relative):
    if (
        not isinstance(relative, str)
        or not relative
        or "\\" in relative
        or Path(relative).is_absolute()
        or any(part in {"", ".", ".."} for part in relative.split("/"))
    ):
        raise ValueError("proof must use canonical relative path")
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("proof path escapes evidence directory or is missing")
    return path


def measured_gripper_row(sample):
    """Read the original hash-bound CSV, rather than re-labelling metadata."""
    source = sample.get("source")
    if not isinstance(source, str) or not Path(source).is_absolute():
        raise ValueError(
            "recorded measurement requires readable absolute source directory"
        )
    root = Path(source).resolve()
    path = (root / "gripper_state.csv").resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("recorded gripper CSV missing or escapes source directory")
    hashes = sample.get("source_hashes")
    if not isinstance(hashes, dict):
        raise TypeError("recorded gripper CSV source hashes must be an object")
    expected = hashes.get("gripper_state.csv")
    if not _digest(expected) or sha256(path) != expected:
        raise ValueError("recorded gripper CSV hash mismatch")
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or len(set(reader.fieldnames)) != len(
            reader.fieldnames
        ):
            raise ValueError("duplicate or missing recorded CSV columns")
        rows = list(reader)
    try:
        indices = [int(row["frame_index"]) for row in rows]
        frame = sample["frame_index"]
        if (
            indices != list(range(1, len(rows) + 1))
            or frame > len(rows)
            or (
                "csv_row_index_zero_based" in sample
                and (
                    type(sample["csv_row_index_zero_based"]) is not int
                    or sample["csv_row_index_zero_based"] != frame - 1
                )
            )
        ):
            raise ValueError("recorded gripper CSV frame/row mismatch")
        row = rows[frame - 1]
        timestamp = _finite(float(row["timestamp_sec"]), "CSV timestamp")
        width = _finite(float(row["gripper_width"]), "CSV gripper width")
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("invalid recorded gripper CSV row") from exc
    if (
        timestamp != sample["recorded_wall_time_s"]
        or width != sample["measured_gripper_width_m"]
    ):
        raise ValueError("recorded gripper CSV measurement/time mismatch")
    if sha256(path) != expected:
        raise ValueError("recorded gripper CSV changed during measurement")
    return path, expected, row


class RecordedEvidence:
    """Strict sidecar importer; all accepted external facts remain claims.

    Envelope: {schema, entries: [{context, facts: [{fact, value, method,
    proof: {path, sha256}}]}]}. Context is exactly ``context_for_sample``.
    The sidecar may cover a subset of selected samples; others stay unknown.
    """

    def __init__(self, path: Path, samples: list[dict]):
        self.path = Path(path).resolve()
        self.bindings = {self.path: sha256(self.path)}
        self.entries = {}
        doc = json.loads(self.path.read_text(), object_pairs_hook=_strict_object)
        if (
            not isinstance(doc, dict)
            or set(doc) != {"schema", "entries"}
            or doc["schema"] != SCHEMA
            or not isinstance(doc["entries"], list)
        ):
            raise ValueError("invalid recorded evidence schema")
        by_id = {sample["sample_id"]: sample for sample in samples}
        if len(by_id) != len(samples):
            raise ValueError("duplicate sample identity")
        for entry in doc["entries"]:
            if not isinstance(entry, dict) or set(entry) != {"context", "facts"}:
                raise ValueError("invalid recorded evidence entry")
            context = entry["context"]
            if not isinstance(context, dict) or set(context) != CONTEXT_KEYS:
                raise ValueError("invalid recorded evidence context")
            sample_id = context["sample_id"]
            if not isinstance(sample_id, str) or sample_id not in by_id:
                raise ValueError("recorded evidence sample identity mismatch")
            expected = context_for_sample(by_id[sample_id])
            if any(
                type(context[key]) is not type(value) or context[key] != value
                for key, value in expected.items()
            ):
                raise ValueError("recorded evidence context identity mismatch")
            if sample_id in self.entries:
                raise ValueError("duplicate recorded evidence sample")
            if not isinstance(entry["facts"], list) or not entry["facts"]:
                raise ValueError("nonempty external fact list required")
            # A sample identifier locates a measurement; it does not identify
            # an object for an externally asserted empty/geometry/holding fact.
            # Even an explicit target remains a declaration, not a tracker proof.
            if context["target_identity_basis"] != "provided_target":
                raise ValueError(
                    "external facts require explicit sample target_object_id"
                )
            facts, seen = [], set()
            for fact in entry["facts"]:
                if not isinstance(fact, dict) or set(fact) != {
                    "fact",
                    "value",
                    "method",
                    "proof",
                }:
                    raise ValueError("invalid external review fact")
                name = fact["fact"]
                if not isinstance(name, str) or name not in gate.FACT_NAMES:
                    raise ValueError("unknown external review fact")
                if name in seen:
                    raise ValueError("duplicate external review fact")
                seen.add(name)
                if fact["value"] is not None and type(fact["value"]) is not bool:
                    raise ValueError("external review fact must be strict bool or null")
                if fact["method"] != gate.FACT_METHODS[name]:
                    raise ValueError("external review method mismatch")
                if name in gate.GEOMETRY_FACTS and not context["calibration_version"]:
                    raise ValueError("geometry/holding requires sample calibration")
                proof = fact["proof"]
                if (
                    not isinstance(proof, dict)
                    or set(proof) != {"path", "sha256"}
                    or not _digest(proof["sha256"])
                ):
                    raise ValueError("invalid external proof binding")
                proof_path = _proof_path(self.path.parent, proof["path"])
                if sha256(proof_path) != proof["sha256"]:
                    raise ValueError("external proof hash mismatch")
                self.bindings[proof_path] = proof["sha256"]
                facts.append(
                    {
                        **fact,
                        "origin": "external_review_claim",
                        "independently_verified": False,
                    }
                )
            self.entries[sample_id] = {"context": context, "facts": facts}
        self.verify_unchanged()

    def verify_unchanged(self):
        if any(sha256(path) != digest for path, digest in self.bindings.items()):
            raise ValueError("recorded evidence input changed during audit")


def observation_for_sample(record, sample, evidence: RecordedEvidence | None = None):
    """Return typed unknown aperture classifications plus review claims, if any."""
    width = _finite(sample["measured_gripper_width_m"], "measured_gripper_width_m")
    fraction = _finite(
        sample["measured_gripper_open_fraction"], "measured_gripper_open_fraction"
    )
    if width < 0 or fraction < 0:
        raise ValueError("negative recorded gripper measurement")
    context = context_for_sample(sample)
    csv_path, csv_digest, csv_row = measured_gripper_row(sample)
    provenance = f"gripper-csv-sha256:{csv_digest}"
    common = {
        key: context[key]
        for key in (
            "target_object_id",
            "observation_id",
            "captured_ms",
            "source",
            "calibration_version",
            "policy_epoch",
        )
    }
    facts = {
        name: gate.FactEvidence(
            name, None, provenance=provenance, method="gripper_measurement", **common
        )
        for name in ("open_measured", "closed_measured")
    }
    external = []
    if evidence is not None:
        evidence.verify_unchanged()
        entry = evidence.entries.get(sample["sample_id"])
        if entry is not None:
            if entry["context"] != context:
                raise ValueError("recorded evidence context changed")
            external = entry["facts"]
            for fact in external:
                facts[fact["fact"]] = gate.FactEvidence(
                    fact["fact"],
                    fact["value"],
                    method=fact["method"],
                    provenance=f"external-proof-sha256:{fact['proof']['sha256']}",
                    **common,
                )
    observation = gate.GateObservation(
        run_id=f"recorded-{record['seed']}",
        sample_id=sample["sample_id"],
        seq=context["frame_index"],
        facts=tuple(facts.values()),
        **common,
    )
    return observation, {
        "schema": "levi.reset_policy.recorded_measurement.v1",
        "context": context,
        "automatic_measurement": {
            "origin": "automatic_recorded_measurement",
            "measured_gripper_width_m": width,
            "measured_gripper_open_fraction": fraction,
            "provenance": provenance,
            "source_gripper_csv_path": str(csv_path),
            "source_gripper_csv_sha256": csv_digest,
            "source_gripper_csv_row": csv_row,
            "measurement_location": "original_hash_bound_gripper_csv_row",
            "fraction_note": "sample_ratio_retained_without_recomputing_stroke_or_classification",
            "image_mapping": sample.get("image_mapping"),
            "classification_threshold": None,
            "classification_note": "no_reviewed_threshold_no_empty_or_holding_inference",
            "facts": [
                asdict(fact) for fact in facts.values() if fact.provenance == provenance
            ],
        },
        "external_review_claims": external,
        "external_evidence_sidecar": {
            "path": str(evidence.path),
            "sha256": evidence.bindings[evidence.path],
            "proof_paths_relative_to": str(evidence.path.parent),
        }
        if evidence is not None
        else None,
        "synthetic": False,
        "independently_verified": False,
        "physical_allowed": False,
        "model_proposal_allowed": False,
    }
