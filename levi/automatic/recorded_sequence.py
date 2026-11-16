"""Auditable historical measurement sequences; never counterfactual feedback.

Only local files are read. A policy chunk belongs to its saved sample, never to
the following ten frames. Even a compatible historical gripper command is not
an execution receipt for a new skill request.
"""

from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from . import policy_replay as replay
from . import recorded_providers as providers
from . import regrasp_gate as gate

SCHEMA = "levi.reset_recorded_sequence.v1"


def _read_json(path):
    return json.loads(Path(path).read_text(), object_pairs_hook=replay._strict_object)


def _number(value, name):
    if isinstance(value, bool):
        raise TypeError(f"invalid numeric {name}")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"nonfinite {name}")
    return value


def _rgb_binding(image):
    """Bind original-resolution uint8 RGB pixels in canonical HWC C order."""
    if image.dtype != np.uint8 or image.ndim != 3 or image.shape[-1] != 3:
        raise ValueError("source/sample image must be HWC uint8 RGB")
    return {
        "rgb_sha256": hashlib.sha256(image.tobytes(order="C")).hexdigest(),
        "rgb_shape": list(image.shape),
        "rgb_dtype": "uint8",
    }


def _video_timing(path: Path, count: int) -> list[dict]:
    """Decode source PTS and RGB pixels exactly as ``policy_replay._images``.

    Preparation stores cv2 BGR-to-RGB pixels directly, without resize/letterbox.
    Pixel bindings prevent a replacement NPZ image with otherwise valid metadata
    and a newly calculated archive hash from masquerading as this source frame.
    """
    import cv2

    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise ValueError(f"cannot open saved video: {path.name}")
        if round(capture.get(cv2.CAP_PROP_FRAME_COUNT)) != count:
            raise ValueError(f"video frame count mismatch: {path.name}")
        fps = _number(capture.get(cv2.CAP_PROP_FPS), "video FPS")
        if fps <= 0:
            raise ValueError("invalid recorded video FPS")
        result = []
        for index in range(count):
            ok, image = capture.read()
            if (
                not ok
                or image is None
                or round(capture.get(cv2.CAP_PROP_POS_FRAMES)) != index + 1
            ):
                raise ValueError("saved video frame read/mapping failed")
            pts = _number(capture.get(cv2.CAP_PROP_POS_MSEC) / 1000, "video PTS")
            if pts < 0 or (result and pts <= result[-1]["decoder_pts_s"]):
                raise ValueError("non-increasing saved video PTS")
            rgb_binding = _rgb_binding(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
            result.append(
                {
                    "video_frame_index_zero_based": index,
                    "decoder_pts_s": pts,
                    "container_fps": fps,
                    **rgb_binding,
                    "pixel_transform": "opencv_BGR2RGB_original_resolution_no_resize",
                    "decoder_opencv_version": cv2.__version__,
                }
            )
        if capture.read()[0]:
            raise ValueError("saved video contains extra frames")
        return result
    finally:
        capture.release()


def _identity(samples, name):
    values = [sample.get(name) for sample in samples]
    if any(
        value != values[0] or type(value) is not type(values[0]) for value in values
    ):
        raise ValueError(f"inconsistent episode {name}")
    value = values[0]
    if value is not None and (
        (name == "policy_epoch" and (type(value) is not int or value < 1))
        or (
            name != "policy_epoch" and (not isinstance(value, str) or not value.strip())
        )
    ):
        raise ValueError(f"invalid episode {name}")
    return value


def _provider_evidence(provider, frame, episode, bindings):
    evidence = provider.provide(
        deepcopy(frame),
        episode=deepcopy(
            {key: value for key, value in episode.items() if key != "frames"}
        ),
    )
    if (
        not isinstance(evidence, dict)
        or evidence.get("schema") != providers.SCHEMA
        or evidence.get("context") != frame["context"]
        or not isinstance(evidence.get("facts"), list)
    ):
        raise ValueError("provider evidence context/schema mismatch")
    facts, seen = [], set()
    for item in evidence["facts"]:
        if not isinstance(item, dict):
            raise TypeError("provider fact must be an object")
        name, value = item.get("fact"), item.get("value")
        if name not in gate.FACT_NAMES or name in seen:
            raise ValueError("unknown or duplicate provider fact")
        seen.add(name)
        if (value is not None and type(value) is not bool) or item.get(
            "method"
        ) != gate.FACT_METHODS[name]:
            raise ValueError("invalid provider fact value/method")
        if (
            not isinstance(item.get("reason"), str)
            or not item["reason"]
            or not item.get("provenance")
        ):
            raise ValueError("provider fact requires reason and provenance")
        context = frame["context"]
        if value is not None:
            if not context["target_object_id"] or context["policy_epoch"] is None:
                raise ValueError(
                    "classified provider fact requires explicit target and epoch"
                )
            if name in gate.GEOMETRY_FACTS and not context["calibration_version"]:
                raise ValueError("classified geometry/holding requires calibration")
            proofs = item.get("proof_bindings")
            root = getattr(provider, "proof_root", None)
            if (
                item.get("review_claimed") is not True
                or not isinstance(proofs, list)
                or not proofs
                or root is None
            ):
                raise ValueError(
                    "classified fact requires an external review claim and file proofs"
                )
            root = Path(root).resolve()
            for proof in proofs:
                relative = proof.get("path") if isinstance(proof, dict) else None
                if (
                    not isinstance(relative, str)
                    or not relative
                    or "\\" in relative
                    or Path(relative).is_absolute()
                    or any(part in {"", ".", ".."} for part in relative.split("/"))
                ):
                    raise ValueError("provider proof must use canonical relative path")
                path = (root / relative).resolve()
                if (
                    not path.is_relative_to(root)
                    or not path.is_file()
                    or replay.sha256(path) != proof.get("sha256")
                ):
                    raise ValueError(
                        "provider proof missing/changed or escapes proof root"
                    )
                if path in bindings and bindings[path] != proof["sha256"]:
                    raise ValueError(
                        "provider proof conflicts with original input binding"
                    )
                bindings[path] = proof["sha256"]
            facts.append(
                gate.FactEvidence(
                    fact=name,
                    value=value,
                    method=item["method"],
                    target_object_id=context["target_object_id"],
                    observation_id=context["observation_id"],
                    captured_ms=context["captured_ms"],
                    source="recorded_measurement",
                    provenance="file-proof:" + proofs[0]["sha256"],
                    calibration_version=context["calibration_version"],
                    policy_epoch=context["policy_epoch"],
                )
            )
        if item.get("independently_verified") is not False:
            raise ValueError(
                "provider claims cannot assert authenticated independent verification"
            )
    if evidence.get("independently_verified") is not False:
        raise ValueError("provider envelope cannot assert independent verification")
    if (
        evidence.get("physical_allowed") is not False
        or evidence.get("model_proposal_allowed") is not False
    ):
        raise ValueError("provider evidence cannot authorize execution")
    if seen != set(gate.FACT_NAMES):
        raise ValueError(
            "provider must explicitly report every fact, including unknowns"
        )
    # Verify JSON serializability now, before a caller publishes any report.
    json.dumps(evidence, allow_nan=False)
    return evidence, tuple(facts)


def _prediction_records(path, samples, bindings, manifest_path, manifest):
    if path is None:
        return {}, [], None
    path = Path(path).resolve()
    bindings[path] = replay.sha256(path)
    doc = _read_json(path)
    if (
        not isinstance(doc, dict)
        or doc.get("schema") != "levi.reset_policy.predictions.v1"
        or not isinstance(doc.get("records"), list)
    ):
        raise ValueError("invalid predictions schema")
    runtime_path = path.parent / "manifest.json"
    if not runtime_path.is_file():
        raise ValueError("saved runtime manifest required for predictions")
    bindings[runtime_path] = replay.sha256(runtime_path)
    runtime = _read_json(runtime_path)
    if (
        not isinstance(runtime, dict)
        or runtime.get("schema") != "levi.reset_policy.manifest.v1"
        or runtime.get("status") != "completed"
        or runtime.get("weights_modified") is not False
        or any(
            item.get("physical_execution") is not False
            or item.get("closed_loop") is not False
            for item in (runtime, doc, manifest)
        )
    ):
        raise ValueError("predictions require completed offline inference")
    if (
        runtime.get("sample_manifest_sha256") != bindings[manifest_path]
        or Path(runtime.get("sample_manifest", "")).resolve() != manifest_path
    ):
        raise ValueError("prediction sample manifest identity/hash mismatch")
    checkpoint = runtime.get("checkpoint")
    if (
        not isinstance(checkpoint, str)
        or not checkpoint
        or doc.get("checkpoint") != checkpoint
        or Path(checkpoint).name != "reset_r1_step20000"
    ):
        raise ValueError("prediction checkpoint identity mismatch")
    seeds = runtime.get("seeds")
    if (
        not isinstance(seeds, list)
        or not seeds
        or any(type(seed) is not int or not 0 <= seed < 2**32 for seed in seeds)
        or len(set(seeds)) != len(seeds)
    ):
        raise ValueError("runtime must declare distinct uint32 seeds")
    inventory = runtime.get("trained_prompts")
    if (
        not isinstance(inventory, list)
        or not inventory
        or any(not isinstance(text, str) or not text.strip() for text in inventory)
    ):
        raise ValueError("invalid checkpoint trained_prompts inventory")
    trained = {replay.normalized_prompt(text) for text in inventory}
    if len(trained) != len(inventory) or any(
        not text.removeprefix("Reset: ").strip() for text in trained
    ):
        raise ValueError("duplicate/empty checkpoint trained_prompts instruction")
    known = {sample["sample_id"]: sample for sample in samples}
    result = {}
    for record in doc["records"]:
        if not isinstance(record, dict):
            raise TypeError("prediction must be an object")
        sample_id, seed = record.get("sample_id"), record.get("seed")
        if sample_id not in known or type(seed) is not int or seed not in seeds:
            raise ValueError("prediction sample/seed mismatch")
        key = (sample_id, seed)
        if key in result:
            raise ValueError("duplicate prediction sample/seed")
        sample = known[sample_id]
        if (
            record.get("source_sample") != sample
            or record.get("prompt") != sample["prompt"]
            or record.get("effective_prompt")
            != replay.normalized_prompt(sample["prompt"])
        ):
            raise ValueError("prediction source sample/prompt mismatch")
        if type(sample.get("prompt_in_training")) is not bool or record.get(
            "prompt_seen_in_training"
        ) is not (record["effective_prompt"] in trained):
            raise ValueError("prediction training prompt membership mismatch")
        actions = record.get("actions")
        if (
            not isinstance(actions, list)
            or len(actions) != 10
            or any(
                not isinstance(action, list)
                or len(action) != 7
                or any(
                    type(value) not in (int, float) or not math.isfinite(value)
                    for value in action
                )
                for action in actions
            )
        ):
            raise ValueError(
                "prediction must contain ten finite seven-dimensional rows"
            )
        result[key] = record
    if set(result) != {(sample_id, seed) for sample_id in known for seed in seeds}:
        raise ValueError("incomplete sample/seed prediction coverage")
    return (
        result,
        sorted(seeds),
        {
            "checkpoint": checkpoint,
            "runtime_manifest_path": str(runtime_path),
            "runtime_manifest_sha256": bindings[runtime_path],
            "identity_basis": "saved_runtime_manifest_bound_not_model_execution_authentication",
            "current_prompt_membership_basis": "effective_prompt_matched_against_runtime_trained_prompts",
            "weight_identity_note": runtime.get("weight_identity_note"),
            "parameter_bytes_rehashed": False,
            "contract": runtime.get("contract"),
        },
    )


def _sequence_audit(episode, records, seeds):
    """Consume each historical frame once per seed; never simulate skill effects."""
    traces = []
    for seed in seeds or [None]:
        state, pending_skill, divergence, suspended = None, None, False, False
        steps = []
        for frame in episode["frames"]:
            context = frame["context"]
            boundary = state is None or frame["gap_before_s"] is not None
            if boundary:
                state = gate.GateState(
                    run_id=f"{episode['episode_id']}:seed:{seed}:segment:{frame['segment_index']}",
                    sample_id=episode["episode_id"],
                    policy_epoch=context["policy_epoch"] or 1,
                    target_object_id=context["target_object_id"],
                    calibration_version=context["calibration_version"],
                )
                pending_skill, divergence, suspended = None, False, False
            before = asdict(state)
            conflict = None
            if pending_skill:
                expected = {"open_gripper": "open", "close_gripper": "close"}.get(
                    pending_skill
                )
                if (
                    expected
                    and frame["measurements"]["last_gripper_command"] != expected
                ):
                    conflict = (
                        "new_skill_conflicts_with_next_historical_gripper_command"
                    )
                    divergence = True
                pending_skill = None
            observation = gate.GateObservation(
                run_id=state.run_id,
                sample_id=state.sample_id,
                policy_epoch=state.policy_epoch,
                seq=frame["frame_index"],
                captured_ms=context["captured_ms"],
                target_object_id=context["target_object_id"],
                observation_id=frame["observation_id"],
                calibration_version=context["calibration_version"],
                facts=frame["_gate_facts"],
            )
            record = records.get((frame.get("sample_id"), seed))
            decisions = []
            if record is not None and not suspended:
                updated = state
                for index, action in enumerate(record["actions"]):
                    candidate, decision = gate.advance_regrasp(
                        state, observation, action, now_ms=context["captured_ms"]
                    )
                    decisions.append({"action_row": index, **decision})
                    if index == 0:
                        updated = candidate
                state = updated
                if decisions[0]["required_skill"] is not None:
                    pending_skill = decisions[0]["required_skill"]
                    suspended = True
            else:
                state = replace(
                    state,
                    after_seq=frame["frame_index"],
                    after_ms=context["captured_ms"],
                )
            steps.append(
                {
                    "observation_id": frame["observation_id"],
                    "frame_index": frame["frame_index"],
                    "segment_index": frame["segment_index"],
                    "state_before": before,
                    "state_after": asdict(state),
                    "status": "divergence"
                    if divergence
                    else "historical_only_after_unexecuted_request"
                    if suspended and not decisions
                    else "proposal_audited"
                    if decisions
                    else "measurement_only",
                    "reason": conflict
                    or (
                        "new_request_has_no_execution_receipt"
                        if suspended
                        else "saved_proposal_unavailable"
                        if record is None
                        else "same_observation_action_audit"
                    ),
                    "fact_resolution": gate.resolve_gate_evidence(
                        observation, now_ms=context["captured_ms"]
                    ),
                    "decisions": decisions,
                    "sequence_step_action_row": 0 if decisions else None,
                    "raw_chunk": record["actions"] if record else None,
                    "raw_chunk_scope": "all_rows_belong_to_this_saved_observation_not_future_frames",
                    "raw_chunk_available": record is not None,
                    "phase_feedback_consumed": False,
                    "counterfactual_feedback_allowed": False,
                    "historical_exact_replay": False,
                    "physical_allowed": False,
                    "logical_epoch_is_replay_local": context["policy_epoch"] is None,
                    "gap_resets_evidence_state": boundary,
                }
            )
        traces.append(
            {"seed": seed, "steps": steps, "feedback_from_new_actions": False}
        )
    for frame in episode["frames"]:
        frame.pop("_gate_facts", None)
    return traces


def build_recorded_sequence(
    samples_manifest: Path,
    *,
    predictions: Path | None = None,
    provider: providers.EvidenceProvider | None = None,
    gap_threshold_s: float = 0.5,
) -> dict:
    """Return a JSON-safe file-only report; the caller owns output publication.

    Source paths come only from the selected hash-bound manifest. Stable episode
    identity uses source bytes, not developer paths. All original files, selected
    NPZs, decoded videos and provider proofs are checked again before returning.
    """
    gap_threshold_s = _number(gap_threshold_s, "gap threshold")
    if gap_threshold_s <= 0:
        raise ValueError("gap threshold must be positive")
    manifest_path = Path(samples_manifest).resolve()
    bindings = {manifest_path: replay.sha256(manifest_path)}
    manifest = _read_json(manifest_path)
    samples = manifest.get("samples") if isinstance(manifest, dict) else None
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != "levi.reset_policy.samples.v1"
        or not isinstance(samples, list)
        or not samples
    ):
        raise ValueError("nonempty selected sample manifest required")
    by_source, ids, npz_images = {}, set(), {}
    for sample in samples:
        if (
            not isinstance(sample, dict)
            or not isinstance(sample.get("sample_id"), str)
            or sample["sample_id"] in ids
        ):
            raise ValueError("invalid/duplicate selected sample identity")
        ids.add(sample["sample_id"])
        source = Path(sample["source"])
        if not source.is_absolute():
            raise ValueError("source directory must be absolute")
        source = source.resolve()
        by_source.setdefault(source, []).append(sample)
        npz = Path(sample["npz_path"])
        npz = (
            (manifest_path.parent / npz).resolve()
            if not npz.is_absolute()
            else npz.resolve()
        )
        if not npz.is_file() or replay.sha256(npz) != sample.get("npz_sha256"):
            raise ValueError("selected NPZ hash mismatch")
        with np.load(npz, allow_pickle=False) as arrays:
            state = np.asarray(arrays["state7"])
            if (
                state.shape != (7,)
                or not np.isfinite(state).all()
                or not np.array_equal(
                    state, np.asarray(sample["state7"], dtype=np.float32)
                )
            ):
                raise ValueError("selected NPZ state contract mismatch")
            npz_images[sample["sample_id"]] = {}
            for camera, key in (("side", "image"), ("wrist", "wrist_image")):
                value = arrays[key]
                if value.dtype != np.uint8 or value.ndim != 3 or value.shape[-1] != 3:
                    raise ValueError("selected NPZ image contract mismatch")
                npz_images[sample["sample_id"]][camera] = _rgb_binding(value)
        bindings[npz] = sample["npz_sha256"]
    records, seeds, prediction_context = _prediction_records(
        predictions, samples, bindings, manifest_path, manifest
    )
    provider = provider or providers.RecordedMeasurementProvider()
    episodes = []
    for source, selected in by_source.items():
        replay._source_inputs(source, source)
        expected = selected[0].get("source_hashes")
        if (
            not isinstance(expected, dict)
            or set(expected) != set(replay.SOURCE_FILES)
            or any(sample.get("source_hashes") != expected for sample in selected)
        ):
            raise ValueError("incomplete/inconsistent episode source hashes")
        for name, digest in expected.items():
            path = source / name
            if replay.sha256(path) != digest:
                raise ValueError(f"source hash mismatch: {name}")
            bindings[path] = digest
        data = replay.read_episode(source, frames=[1])
        count = data["summary"]["frame_count"]
        identity = hashlib.sha256(
            json.dumps(expected, sort_keys=True).encode()
        ).hexdigest()
        episode = {
            "episode_id": f"recorded-{identity}",
            "source": str(source),
            "source_hashes": dict(expected),
            "prompt": data["summary"]["prompt"],
            "target_object_id": _identity(selected, "target_object_id"),
            "calibration_version": _identity(selected, "calibration_version"),
            "policy_epoch": _identity(selected, "policy_epoch"),
            "recording_metadata": {
                key: data["metadata"].get(key)
                for key in (
                    "cameras",
                    "state_source",
                    "gripper_control",
                    "media_storage",
                    "safety",
                )
            },
            "frames": [],
            "gaps": [],
        }
        timing = {
            camera: _video_timing(source / f"{camera}_camera.mp4", count)
            for camera in ("side", "wrist")
        }
        selected_by_frame = {}
        for sample in selected:
            index = sample.get("frame_index")
            if (
                type(index) is not int
                or not 1 <= index <= count
                or index in selected_by_frame
            ):
                raise ValueError("invalid/duplicate selected source frame")
            selected_by_frame[index] = sample
        previous, segment = None, 0
        start = float(data["rows"]["frames.csv"][0]["timestamp_sec"])
        for index in range(count):
            rows = {name: table[index] for name, table in data["rows"].items()}
            grip = rows["gripper_state.csv"]
            timestamp = float(grip["timestamp_sec"])
            delta = timestamp - previous if previous is not None else None
            gap = delta if delta is not None and delta > gap_threshold_s else None
            if gap is not None:
                segment += 1
                episode["gaps"].append(
                    {
                        "after_frame_index": index,
                        "before_frame_index": index + 1,
                        "duration_s": gap,
                        "reason": "recording_clock_gap",
                        "cross_gap_evidence_allowed": False,
                    }
                )
            observation_id = f"{episode['episode_id']}:frame:{index + 1}"
            state7 = replay._state7(data, index).tolist()
            frame = {
                "observation_id": observation_id,
                "frame_index": index + 1,
                "csv_row_index_zero_based": index,
                "captured_ms": round(timestamp * 1000),
                "recorded_wall_time_s": timestamp,
                "recorded_elapsed_s": timestamp - start,
                "delta_from_previous_s": delta,
                "gap_before_s": gap,
                "segment_index": segment,
                "image_mapping": {
                    camera: values[index] for camera, values in timing.items()
                },
                "context": {
                    "episode_id": episode["episode_id"],
                    "observation_id": observation_id,
                    "frame_index": index + 1,
                    "captured_ms": round(timestamp * 1000),
                    "target_object_id": episode["target_object_id"],
                    "calibration_version": episode["calibration_version"],
                    "policy_epoch": episode["policy_epoch"],
                },
                "source_rows": rows,
                "measurements": {
                    "measured_gripper_width_m": float(grip["gripper_width"]),
                    "measured_gripper_open_fraction": float(grip["gripper_width"])
                    / data["stroke_m"],
                    "commanded_gripper_width_m": float(grip["commanded_width_m"]),
                    "last_gripper_command": grip["last_gripper_command"],
                    "model_input_state7": state7,
                    "pose_xyz_m": [
                        float(rows["end_effector_pose.csv"][key])
                        for key in ("px", "py", "pz")
                    ],
                    "pose_quaternion_xyzw": [
                        float(rows["end_effector_pose.csv"][key])
                        for key in ("qx", "qy", "qz", "qw")
                    ],
                },
                "measurement_clock_note": "CSV wall-clock read time; video PTS is not sensor exposure time",
                "physical_allowed": False,
                "feedback_from_new_actions": False,
            }
            sample = selected_by_frame.get(index + 1)
            if sample is not None:
                if (
                    sample.get("recorded_wall_time_s") != timestamp
                    or sample.get("measured_gripper_width_m")
                    != frame["measurements"]["measured_gripper_width_m"]
                    or sample.get("csv_row_index_zero_based", index) != index
                ):
                    raise ValueError(
                        "selected sample disagrees with source measurement/time/row"
                    )
                if (
                    sample.get("state7") != state7
                    or sample.get("prompt") != episode["prompt"]
                ):
                    raise ValueError("selected sample state/prompt differs from source")
                for camera, saved in sample.get("image_mapping", {}).items():
                    actual = frame["image_mapping"].get(camera)
                    if actual is None or any(
                        abs(saved[key] - actual[key]) > 1e-6
                        for key in (
                            "video_frame_index_zero_based",
                            "decoder_pts_s",
                            "container_fps",
                        )
                    ):
                        raise ValueError(
                            "selected sample video mapping differs from source"
                        )
                image_bindings = npz_images[sample["sample_id"]]
                for camera, saved_pixels in image_bindings.items():
                    decoded = frame["image_mapping"][camera]
                    if any(
                        saved_pixels[key] != decoded.get(key) for key in saved_pixels
                    ):
                        raise ValueError(
                            f"selected NPZ {camera} pixels differ from decoded source frame"
                        )
                frame["sample_id"] = sample["sample_id"]
                frame["npz_sha256"] = sample["npz_sha256"]
                frame["npz_image_bindings"] = image_bindings
                frame["npz_pixels_match_decoded_source"] = True
            evidence, typed = _provider_evidence(provider, frame, episode, bindings)
            frame["evidence"] = evidence
            frame["facts"] = {item["fact"]: item["value"] for item in evidence["facts"]}
            frame["claimed_facts"] = dict(frame["facts"])
            frame["facts_basis"] = "file_bound_unverified_provider_claims_or_unknown"
            resolution = gate.resolve_gate_evidence(
                gate.GateObservation(
                    run_id=f"{episode['episode_id']}:measurement",
                    sample_id=episode["episode_id"],
                    policy_epoch=episode["policy_epoch"] or 1,
                    seq=index + 1,
                    captured_ms=frame["captured_ms"],
                    target_object_id=episode["target_object_id"],
                    observation_id=observation_id,
                    calibration_version=episode["calibration_version"],
                    facts=typed,
                ),
                now_ms=frame["captured_ms"],
            )
            frame["resolved_facts"] = resolution["values"]
            frame["fact_resolution_errors"] = resolution["errors"]
            frame["missing_facts"] = [
                name
                for name in gate.FACT_NAMES
                if frame["facts"][name] is None or resolution["values"][name] is None
            ]
            frame["_gate_facts"] = typed
            episode["frames"].append(frame)
            previous = timestamp
        episode["sequence_audits"] = _sequence_audit(episode, records, seeds)
        episode["coverage"] = {
            "frame_count": count,
            "selected_sample_count": len(selected),
            "segment_count": segment + 1,
            "gap_count": len(episode["gaps"]),
            "duration_s": previous - start,
            "classified_fact_claim_counts": {
                name: sum(
                    frame["facts"][name] is not None for frame in episode["frames"]
                )
                for name in gate.FACT_NAMES
            },
            "independently_verified_fact_counts": dict.fromkeys(gate.FACT_NAMES, 0),
        }
        episodes.append(episode)
    for path, digest in bindings.items():
        if replay.sha256(path) != digest:
            raise ValueError("recorded sequence input changed during audit")
    document = {
        "schema": SCHEMA,
        "episodes": episodes,
        "physical_execution": False,
        "closed_loop": False,
        "model_proposal_allowed": False,
        "recorded_evidence_independently_verified": False,
        "historical_exact_replay": False,
        "success_rate": None,
        "prediction_context": prediction_context,
        "gap_threshold_s": gap_threshold_s,
        "gap_threshold_scope": "offline evidence continuity only; not a reviewed physical control limit",
        "coverage": {
            "episode_count": len(episodes),
            "frame_count": sum(len(ep["frames"]) for ep in episodes),
            "selected_sample_count": len(samples),
            "prediction_count": len(records),
            "seeds": seeds,
            "gap_count": sum(len(ep["gaps"]) for ep in episodes),
        },
        "provenance": {
            "samples_manifest": str(manifest_path),
            "input_sha256": {str(path): digest for path, digest in bindings.items()},
            "protected_inputs_unchanged": True,
        },
        "limitations": list(replay.LIMITATIONS)
        + [
            "classified_provider_facts_are_file_bound_review_claims_not_authorship_certificates",
            "new_skill_request_suspends_phase_feedback_without_an_execution_receipt",
        ],
    }
    json.dumps(document, allow_nan=False)
    return document
