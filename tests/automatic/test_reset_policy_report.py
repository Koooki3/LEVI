"""A report may describe proposals and unknown evidence, never fake success."""

import json
import shutil

import numpy as np
import pytest

from levi.automatic.policy_replay import normalized_prompt, sha256
from scripts import render_reset_policy_report as report


def fixture(
    tmp_path,
    *,
    prompt="Reset: unseen",
    historical_prompt_seen=False,
    current_prompt_seen=False,
    explicit_target=True,
):
    source = tmp_path / "inputs"
    source.mkdir()
    csv_path = source / "gripper_state.csv"
    csv_path.write_text(
        "frame_index,timestamp_sec,gripper_width\n"
        + "".join(
            f"{frame},{1000 + (frame - 12) / 10},{0.0008 if frame == 13 else 0.08}\n"
            for frame in range(1, 14)
        )
    )
    samples, records = [], []
    for index, phase in enumerate(("pre_close", "first_close")):
        path = source / f"sample_{index}.npz"
        state = np.array([0.3, 0, 0.2, 3.0, 0, 0, 1 - index], np.float32)
        np.savez_compressed(
            path,
            image=np.full((16, 20, 3), 120, np.uint8),
            wrist_image=np.full((16, 20, 3), 180, np.uint8),
            state7=state,
        )
        sample = {
            "sample_id": f"sample_{index}",
            "target_object_id": f"declared_fixture_object_{index}",
            "npz_path": str(path),
            "npz_sha256": sha256(path),
            "prompt": prompt,
            "phase": phase,
            "source": str(source),
            "frame_index": 12 + index,
            "recorded_wall_time_s": 1000 + index / 10,
            "recorded_elapsed_s": 1 + index / 10,
            "state7": state.tolist(),
            "measured_gripper_open_fraction": 1.0 if index == 0 else 0.01,
            "measured_gripper_width_m": 0.08 if index == 0 else 0.0008,
            "commanded_gripper_open_fraction": float(state[6]),
            "prompt_in_training": historical_prompt_seen,
            "source_hashes": {"gripper_state.csv": sha256(csv_path)},
            "image_mapping": {},
        }
        if not explicit_target:
            sample.pop("target_object_id")
        samples.append(sample)
        for seed in (17, 31):
            actions = np.tile(
                [0.3, 0, 0.2, 3.0, 0, 0, 0.2 if seed == 17 else 0.8], (10, 1)
            )
            records.append(
                {
                    "sample_id": sample["sample_id"],
                    "seed": seed,
                    "prompt": prompt,
                    "effective_prompt": normalized_prompt(prompt),
                    "prompt_seen_in_training": current_prompt_seen,
                    "actions": actions.tolist(),
                    "inference_ms": 100.0,
                    "cold_start": not records,
                    "source_sample": sample,
                }
            )
    samples_path = source / "samples.json"
    samples_path.write_text(
        json.dumps(
            {
                "schema": "levi.reset_policy.samples.v1",
                "samples": samples,
                "physical_execution": False,
                "closed_loop": False,
            }
        )
    )
    model = tmp_path / "model"
    model.mkdir()
    predictions = model / "predictions.json"
    predictions.write_text(
        json.dumps(
            {
                "schema": "levi.reset_policy.predictions.v1",
                "checkpoint": "fixture/reset_r1_step20000",
                "physical_execution": False,
                "closed_loop": False,
                "records": records,
            }
        )
    )
    manifest = {
        "schema": "levi.reset_policy.manifest.v1",
        "checkpoint": "fixture/reset_r1_step20000",
        "seeds": [17, 31],
        "status": "completed",
        "physical_execution": False,
        "closed_loop": False,
        "weights_modified": False,
        "sample_manifest": str(samples_path),
        "sample_manifest_sha256": sha256(samples_path),
        "successful_predictions": 4,
        "policy_calls": 4,
        "cold_inference_ms": 100,
        "warm_median_ms": 100,
        "warm_max_ms": 100,
        "load_ms": 50,
        "model": "fixture-reset",
        "trained_prompts": [
            normalized_prompt(prompt) if current_prompt_seen else "Reset: fixture known"
        ],
        "checkpoint_step": 20000,
        "llm_calls": 0,
    }
    (model / "manifest.json").write_text(json.dumps(manifest))
    return predictions, samples_path


@pytest.mark.parametrize("historical,current", [(False, True), (True, False)])
def test_historical_and_checkpoint_prompt_membership_are_independent(
    tmp_path, historical, current
):
    predictions, samples = fixture(
        tmp_path,
        historical_prompt_seen=historical,
        current_prompt_seen=current,
    )
    before = {path: path.read_bytes() for path in (predictions, samples)}
    output = tmp_path / "report"
    analysis = report.render_report(predictions, samples, output)
    for row in analysis["rows"]:
        assert row["historical_server_prompt_in_training"] is historical
        assert row["current_checkpoint_prompt_in_training"] is current
    page = (output / "index.html").read_text()
    assert f"历史录制服务训练清单：<b>{'见过' if historical else '未见过'}</b>" in page
    assert f"本次 checkpoint 训练清单：<b>{'见过' if current else '未见过'}</b>" in page
    assert (
        analysis["prompt_membership_basis"]["model_role_inferred_from_filename"]
        is False
    )
    assert all(path.read_bytes() == content for path, content in before.items())


@pytest.mark.parametrize(
    "original,effective",
    [
        (
            "  reset: pick_the_eggplant\ninto tray  ",
            "Reset: pick the eggplant into tray",
        ),
        ("pick_the_eggplant", "Reset: pick the eggplant"),
    ],
)
def test_effective_prompt_uses_runner_normalization_and_preserves_original(
    tmp_path, original, effective
):
    from scripts import offline_reset_policy as runner

    predictions, samples = fixture(tmp_path, prompt=original, current_prompt_seen=True)
    analysis, _, _ = report.analyse(predictions, samples)
    assert runner.normalized_prompt(original) == effective
    for row in analysis["rows"]:
        assert row["original_prompt"] == original
        assert row["effective_prompt"] == effective
        assert row["current_checkpoint_prompt_in_training"] is True


@pytest.mark.parametrize("current", [False, True])
@pytest.mark.parametrize("tampered", [None, "true", 1, "opposite"])
def test_checkpoint_prompt_flag_is_recomputed_from_its_own_inventory(
    tmp_path, current, tampered
):
    predictions, samples = fixture(tmp_path, current_prompt_seen=current)
    doc = json.loads(predictions.read_text())
    doc["records"][0]["prompt_seen_in_training"] = (
        not current if tampered == "opposite" else tampered
    )
    predictions.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="checkpoint training-prompt label"):
        report.render_report(predictions, samples, tmp_path / "report")
    assert not (tmp_path / "report").exists()


@pytest.mark.parametrize(
    "inventory",
    [
        None,
        [],
        "Reset: unseen",
        [None],
        [True],
        [""],
        ["  "],
        ["Reset: "],
        ["_"],
        ["Reset: a_b", "Reset: a b"],
    ],
)
def test_checkpoint_prompt_inventory_is_required_and_unambiguous(tmp_path, inventory):
    predictions, samples = fixture(tmp_path)
    path = predictions.parent / "manifest.json"
    runtime = json.loads(path.read_text())
    runtime["trained_prompts"] = inventory
    path.write_text(json.dumps(runtime))
    with pytest.raises(ValueError, match="trained_prompts"):
        report.render_report(predictions, samples, tmp_path / "report")
    assert not (tmp_path / "report").exists()


def test_gate_keeps_missing_facts_unknown_for_open_and_closed_aperture(tmp_path):
    predictions, samples = fixture(tmp_path)
    analysis, _, _ = report.analyse(predictions, samples)
    assert analysis["success_rate"] is None
    assert analysis["gate_allowed_count"] == 0
    assert analysis["grasp_improvement_verified"] is False
    assert analysis["gate_reasons"] == {"empty_not_verified": 40}
    assert analysis["complete_action_audit"]["raw_action_rows"] == 40
    assert analysis["by_phase"]["pre_close"]["proposed_close_fraction"] == 0.5
    for row in analysis["rows"]:
        assert row["executed_action"] is None
        assert row["gate"]["model_proposal_allowed"] is False
        assert row["gate"]["required_skill"] is None
        assert row["gate"]["evidence"]["empty_verified"] is None
        assert row["gate"]["evidence"]["holding_verified"] is None
        assert row["clock"]["real_time_freshness_verified"] is False
        assert len(row["recorded"]["decisions"]) == 10
        assert [d["action_row"] for d in row["recorded"]["decisions"]] == list(
            range(10)
        )
        assert all(d["status"] == "unknown" for d in row["recorded"]["decisions"])
    # Aperture is a saved diagnostic, without an independent fact binding.
    assert analysis["rows"][0]["recorded"]["observation"]["open_measured"] is True
    assert analysis["rows"][2]["recorded"]["observation"]["open_measured"] is False


def test_report_has_local_images_raw_outputs_and_explicit_limitations(tmp_path):
    predictions, samples = fixture(tmp_path)
    output = tmp_path / "report"
    result = report.render_report(predictions, samples, output)
    assert result["prediction_count"] == 4
    page = (output / "index.html").read_text()
    assert "复用的模型动作块" in page
    assert "这些数值来自保存的推理记录，不是本次审计耗时" in page
    assert report.BOUNDARY in page
    assert "历史录制服务训练清单" in page
    assert "本次 checkpoint 训练清单" in page
    assert "未见过" in page and "原句保留" in page
    assert "不是优化成功率" in page
    assert "逻辑回放" in page
    assert "命令开度" in page and "实测开度" in page
    assert "http://" not in page and "https://" not in page
    assert len(list((output / "images").glob("*.jpg"))) == 4
    assert (output / "predictions.json").read_bytes() == predictions.read_bytes()
    stored = json.loads((output / "analysis.json").read_text())
    assert (
        stored["rows"][0]["raw_actions"]
        == json.loads(predictions.read_text())["records"][0]["actions"]
    )
    assert stored["physical_execution"] is False
    with pytest.raises(FileExistsError):
        report.render_report(predictions, samples, output)


def test_page_escapes_saved_prompt_instead_of_injecting_markup(tmp_path):
    predictions, samples = fixture(
        tmp_path, prompt='Reset: <img src=x onerror="alert(1)">'
    )
    output = tmp_path / "report"
    report.render_report(predictions, samples, output)
    page = (output / "index.html").read_text()
    assert "<img src=x" not in page
    assert "&lt;img src=x" in page


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "failed"),
        ("physical_execution", True),
        ("closed_loop", True),
        ("weights_modified", True),
        ("sample_manifest_sha256", "wrong"),
        ("successful_predictions", 3),
    ],
)
def test_failed_or_mismatched_runtime_cannot_be_published_as_completed(
    tmp_path, field, value
):
    predictions, samples = fixture(tmp_path)
    path = predictions.parent / "manifest.json"
    runtime = json.loads(path.read_text())
    runtime[field] = value
    path.write_text(json.dumps(runtime))
    with pytest.raises(ValueError):
        report.render_report(predictions, samples, tmp_path / "report")
    assert not (tmp_path / "report").exists()


def test_changed_input_bytes_are_refused_before_rendering(tmp_path):
    predictions, samples = fixture(tmp_path)
    path = samples.parent / "sample_0.npz"
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        report.analyse(predictions, samples)


@pytest.mark.parametrize(
    "mutation",
    ["duplicate", "wrong_prompt", "wrong_provenance", "nonfinite", "bad_shape"],
)
def test_prediction_rows_are_bound_and_numeric(tmp_path, mutation):
    predictions, samples = fixture(tmp_path)
    doc = json.loads(predictions.read_text())
    first = doc["records"][0]
    if mutation == "duplicate":
        doc["records"][1] = first
    elif mutation == "wrong_prompt":
        first["prompt"] = "other"
    elif mutation == "wrong_provenance":
        first["source_sample"]["frame_index"] = 99
    elif mutation == "nonfinite":
        first["actions"][0][6] = float("nan")
    else:
        first["actions"] = [[0] * 7]
    predictions.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        report.analyse(predictions, samples)


def test_cached_audit_checks_every_row_and_all_named_synthetic_sequences(tmp_path):
    predictions, samples = fixture(tmp_path)
    before = {path: path.read_bytes() for path in (predictions, samples)}
    analysis, _, _ = report.analyse(predictions, samples, cached_audit=True)
    counts = analysis["complete_action_audit"]
    assert counts["raw_chunks"] == 4
    assert counts["raw_action_rows"] == counts["recorded_unknown_decisions"] == 40
    assert counts["synthetic_sequences"] == 48
    assert len(counts["synthetic_scenarios"]) == 12
    assert analysis["new_model_calls"] == 0
    assert analysis["closed_loop"] is False
    assert analysis["success_rate"] is None
    assert analysis["grasp_improvement_verified"] is False
    assert analysis["raw_actions_modified"] is False
    for row in analysis["rows"]:
        assert [run["scenario"] for run in row["synthetic"]] == list(report.SCENARIOS)
        for run in row["synthetic"]:
            assert run["matched"] is True
            assert run["feedback_from_saved_actions"] is False
            assert run["independently_verified"] is False
            for event in run["trace"]:
                if "decision" in event:
                    assert event["decision"]["model_proposal_allowed"] is False
                    assert event["decision"]["physical_allowed"] is False
                    assert event["observation"]["source"] == "synthetic_measurement"
            if run["scenario"] == "contradictory_closure":
                decision = run["trace"][-1]["decision"]
                assert decision["reason"] == "fact_evidence_invalid"
                resolution = decision["evidence"]["fact_resolution"]
                assert "contradictory_gripper_evidence" in resolution["errors"]
                assert all(value is None for value in resolution["values"].values())
    assert all(path.read_bytes() == content for path, content in before.items())


@pytest.mark.parametrize(
    "mutation", ["sample", "seed", "unknown_seed", "duplicate_seed"]
)
def test_missing_coverage_is_rejected_even_if_runtime_counts_are_adjusted(
    tmp_path, mutation
):
    predictions, samples = fixture(tmp_path)
    doc = json.loads(predictions.read_text())
    manifest_path = predictions.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if mutation == "sample":
        doc["records"] = doc["records"][:2]
    elif mutation == "seed":
        doc["records"] = [r for r in doc["records"] if r["seed"] == 17]
    elif mutation == "unknown_seed":
        doc["records"][0]["seed"] = 47
    else:
        manifest["seeds"] = [17, 17, 31]
    manifest["policy_calls"] = manifest["successful_predictions"] = len(doc["records"])
    manifest_path.write_text(json.dumps(manifest))
    predictions.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="coverage|seeds"):
        report.render_report(
            predictions, samples, tmp_path / "report", cached_audit=True
        )
    assert not (tmp_path / "report").exists()


@pytest.mark.parametrize("value", [True, "0.2", None])
def test_raw_action_values_are_not_silently_coerced(tmp_path, value):
    predictions, samples = fixture(tmp_path)
    doc = json.loads(predictions.read_text())
    doc["records"][0]["actions"][9][6] = value
    predictions.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="numeric"):
        report.analyse(predictions, samples)


@pytest.mark.parametrize("field", ["checkpoint", "effective_prompt"])
def test_checkpoint_and_effective_prompt_are_bound(tmp_path, field):
    predictions, samples = fixture(tmp_path)
    doc = json.loads(predictions.read_text())
    target = doc if field == "checkpoint" else doc["records"][0]
    target[field] = "changed"
    predictions.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="identity|prompt"):
        report.analyse(predictions, samples)


def test_archived_input_relocation_is_explicit_and_hash_bound(tmp_path):
    predictions, samples = fixture(tmp_path)
    archive = tmp_path / "archive"
    shutil.copytree(samples.parent, archive)
    archived_samples = archive / samples.name
    # The original saved bytes and absolute paths are deliberately unchanged.
    assert archived_samples.read_bytes() == samples.read_bytes()
    with pytest.raises(ValueError, match="identity"):
        report.analyse(predictions, archived_samples)
    shutil.rmtree(samples.parent)
    analysis, _, _ = report.analyse(
        predictions,
        archived_samples,
        relocated_inputs=True,
        cached_audit=True,
    )
    assert analysis["complete_action_audit"]["synthetic_sequences"] == 48
    assert analysis["relocated_inputs"] is True
    (archive / "sample_1.npz").write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        report.analyse(predictions, archived_samples, relocated_inputs=True)


def test_selected_frame_is_included_without_silent_drop(tmp_path):
    predictions, samples = fixture(tmp_path)
    sample_doc = json.loads(samples.read_text())
    doc = json.loads(predictions.read_text())
    sample_doc["samples"][0]["phase"] = "selected_frame"
    for row in doc["records"][:2]:
        row["source_sample"]["phase"] = "selected_frame"
    samples.write_text(json.dumps(sample_doc))
    predictions.write_text(json.dumps(doc))
    manifest_path = predictions.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["sample_manifest_sha256"] = sha256(samples)
    manifest_path.write_text(json.dumps(manifest))
    analysis, _, _ = report.analyse(predictions, samples)
    assert analysis["by_phase"]["selected_frame"]["prediction_count"] == 2
    assert (
        sum(value["prediction_count"] for value in analysis["by_phase"].values()) == 4
    )


def test_cached_report_exposes_synthetic_boundary_and_checks_output_overlap(tmp_path):
    predictions, samples = fixture(tmp_path)
    output = tmp_path / "report"
    report.render_report(predictions, samples, output, cached_audit=True)
    page = (output / "index.html").read_text()
    assert "40 行独立检查" in page
    assert "显式合成序列 48 例" in page
    assert "不是原始动作产生的实测效果" in page
    assert "成功率 null" in page
    with pytest.raises(ValueError, match="protected"):
        report.render_report(predictions, samples, samples.parent / "new_report")
    assert not (samples.parent / "new_report").exists()


def test_bound_measurement_report_preserves_unknowns_without_threshold(tmp_path):
    predictions, samples = fixture(tmp_path)
    analysis, _, _ = report.analyse(predictions, samples, recorded_measurements=True)
    assert analysis["complete_action_audit"]["recorded_unknown_decisions"] == 40
    assert analysis["recorded_evidence_independently_verified"] is False
    for row in analysis["rows"]:
        recorded = row["recorded"]
        assert recorded["aperture_diagnostic_threshold"] is None
        assert recorded["observation"]["open_measured"] is None
        assert len(recorded["observation"]["facts"]) == 2
        assert set(recorded["missing_facts"]) == set(report.regrasp_gate.FACT_NAMES)
        measured = recorded["recorded_evidence"]["automatic_measurement"]
        assert measured["classification_threshold"] is None
        assert measured["measurement_location"] == "original_hash_bound_gripper_csv_row"
        assert measured["source_gripper_csv_sha256"] == sha256(
            samples.parent / "gripper_state.csv"
        )


def _evidence_fixture(tmp_path, samples):
    from levi.automatic.recorded_evidence import SCHEMA, context_for_sample

    root = tmp_path / "external_review"
    root.mkdir()
    proof = root / "review.json"
    proof.write_text('{"note":"external claim without independent certification"}')
    sample = json.loads(samples.read_text())["samples"][0]
    sidecar = root / "evidence.json"
    sidecar.write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "entries": [
                    {
                        "context": context_for_sample(sample),
                        "facts": [
                            {
                                "fact": "empty_verified",
                                "value": True,
                                "method": "scene_empty_verifier",
                                "proof": {"path": proof.name, "sha256": sha256(proof)},
                            }
                        ],
                    }
                ],
            }
        )
    )
    return sidecar, proof


def test_report_consumes_external_claims_and_exposes_missing_facts(tmp_path):
    predictions, samples = fixture(tmp_path)
    sidecar, proof = _evidence_fixture(tmp_path, samples)
    analysis = report.render_report(
        predictions,
        samples,
        tmp_path / "review_report",
        recorded_evidence_path=sidecar,
    )
    assert analysis["complete_action_audit"]["recorded_unknown_decisions"] == 20
    assert analysis["gate_reasons"]["verified_empty_requires_open_confirmation"] == 20
    assert analysis["gate_allowed_count"] == 0
    assert str(sidecar.resolve()) in analysis["input_sha256"]
    assert str(proof.resolve()) in analysis["input_sha256"]
    assert analysis["input_sha256"][str(proof.resolve())] == sha256(proof)
    assert analysis["success_rate"] is None
    for row in analysis["rows"]:
        for decision in row["recorded"]["decisions"]:
            assert decision["model_proposal_allowed"] is False
            assert decision["physical_allowed"] is False
            assert decision["evidence"]["holding_verified"] is None
    page = (tmp_path / "review_report" / "index.html").read_text()
    assert "external_review_claim" in page
    assert "外部审核声明不代表独立验证" in page
    assert "缺失事实：" in page
    assert "approach_verified" in page


def test_report_rejects_changed_external_proof(tmp_path):
    predictions, samples = fixture(tmp_path)
    sidecar, proof = _evidence_fixture(tmp_path, samples)
    proof.write_text("changed external proof")
    with pytest.raises(ValueError, match="hash mismatch"):
        report.analyse(predictions, samples, recorded_evidence_path=sidecar)


def test_report_missing_object_identity_keeps_measurements_but_rejects_claims(tmp_path):
    predictions, samples = fixture(tmp_path, explicit_target=False)
    analysis, _, _ = report.analyse(predictions, samples, recorded_measurements=True)
    assert analysis["complete_action_audit"]["recorded_unknown_decisions"] == 40
    assert all(
        row["recorded"]["recorded_evidence"]["context"]["target_identity_basis"]
        == "sample_scoped_unknown"
        for row in analysis["rows"]
    )
    sidecar, _ = _evidence_fixture(tmp_path, samples)
    with pytest.raises(ValueError, match="explicit sample target_object_id"):
        report.analyse(predictions, samples, recorded_evidence_path=sidecar)


def test_measurement_mode_preserves_legacy_report_by_default(tmp_path):
    predictions, samples = fixture(tmp_path)
    legacy, _, _ = report.analyse(predictions, samples)
    measured, _, _ = report.analyse(predictions, samples, recorded_measurements=True)
    assert legacy["recorded_evidence_mode"] == "legacy_cached_diagnostics"
    assert legacy["rows"][0]["recorded"]["observation"]["open_measured"] is True
    assert measured["rows"][0]["recorded"]["observation"]["open_measured"] is None
    assert legacy["gate_reasons"] == measured["gate_reasons"]
    assert legacy["rows"][0]["raw_actions"] == measured["rows"][0]["raw_actions"]
