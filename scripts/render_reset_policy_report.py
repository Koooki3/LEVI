"""Render recorded-observation policy proposals and evidence-gate decisions.

No robot/simulator is run. Missing evidence remains unknown; filtered commands
are not substituted into the recorded future, and no success rate is inferred.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from levi.automatic import (
    offline_harness,
    policy_audit,
    policy_replay,
    recorded_evidence,
    regrasp_gate,
)
from levi.automatic.offline_worker import atomic_json
from levi.automatic.policy_audit import SCENARIOS, recorded_audit, synthetic_audit
from levi.automatic.policy_replay import (
    normalized_prompt,
    sha256,
    summarize_action_chunk,
)

PHASES = {
    "pre_close": "首次闭爪前一帧",
    "first_close": "首次闭爪命令帧",
    "post_close_8": "闭爪后第 8 帧",
    "selected_frame": "显式选定录制帧",
}
COLORS = ("#5ad5ef", "#ffcb6b", "#d28cff", "#93e3ae", "#ff8585")
BOUNDARY = "缺乏空爪／抓取几何证据，禁止执行，不等于抓取改善。"


def read_json(path: Path):
    return json.loads(path.read_text())


def _finite(value, field):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"invalid numeric {field}")
    return value


def sample_path(sample, samples_path, runtime, *, relocated_inputs=False):
    """Map explicitly relocated, hash-bound cached inputs without rewriting them."""
    saved_manifest = Path(runtime["sample_manifest"])
    saved_path = Path(sample["npz_path"])
    if not saved_path.is_absolute() or not saved_manifest.is_absolute():
        raise ValueError("saved input paths must be absolute")
    try:
        relative = saved_path.relative_to(saved_manifest.parent)
    except ValueError as exc:
        raise ValueError("NPZ input outside manifest directory") from exc
    if ".." in relative.parts:
        raise ValueError("NPZ input traversal")
    path = (samples_path.parent / relative) if relocated_inputs else saved_path
    path = path.resolve()
    if not path.is_relative_to(samples_path.parent):
        raise ValueError("NPZ input outside manifest directory")
    return path


def analyse(
    predictions_path: Path,
    samples_path: Path,
    *,
    cached_audit=False,
    relocated_inputs=False,
    recorded_measurements=False,
    recorded_evidence_path: Path | None = None,
) -> tuple[dict, dict, dict]:
    """Bind completed inference to source bytes before producing any page."""
    predictions_path, samples_path = predictions_path.resolve(), samples_path.resolve()
    prediction_doc = read_json(predictions_path)
    samples_doc = read_json(samples_path)
    runtime = read_json(predictions_path.parent / "manifest.json")
    input_bindings = {
        path: sha256(path)
        for path in (
            predictions_path,
            samples_path,
            predictions_path.parent / "manifest.json",
        )
    }
    source_bindings = {
        Path(path).resolve(): sha256(Path(path))
        for path in (
            __file__,
            offline_harness.__file__,
            policy_audit.__file__,
            policy_replay.__file__,
            recorded_evidence.__file__,
            regrasp_gate.__file__,
        )
    }
    if (
        prediction_doc.get("schema") != "levi.reset_policy.predictions.v1"
        or prediction_doc.get("physical_execution") is not False
        or prediction_doc.get("closed_loop") is not False
        or runtime.get("schema") != "levi.reset_policy.manifest.v1"
        or runtime.get("status") != "completed"
        or runtime.get("physical_execution") is not False
        or runtime.get("closed_loop") is not False
        or runtime.get("weights_modified") is not False
        or samples_doc.get("schema") != "levi.reset_policy.samples.v1"
        or samples_doc.get("physical_execution") is not False
        or samples_doc.get("closed_loop") is not False
    ):
        raise ValueError("only completed offline inference can be reported")
    if (
        runtime.get("sample_manifest_sha256") != sha256(samples_path)
        or (
            not relocated_inputs
            and Path(runtime.get("sample_manifest", "")).resolve() != samples_path
        )
        or Path(runtime.get("sample_manifest", "")).name != samples_path.name
    ):
        raise ValueError("sample manifest identity mismatch")
    seeds = runtime.get("seeds")
    if (
        not isinstance(seeds, list)
        or not seeds
        or any(type(seed) is not int or not 0 <= seed < 2**32 for seed in seeds)
        or len(set(seeds)) != len(seeds)
    ):
        raise ValueError("runtime must declare distinct uint32 seeds")
    if (
        not isinstance(runtime.get("checkpoint"), str)
        or not runtime["checkpoint"]
        or prediction_doc.get("checkpoint") != runtime["checkpoint"]
    ):
        raise ValueError("prediction checkpoint identity mismatch")
    inventory = runtime.get("trained_prompts")
    if (
        not isinstance(inventory, list)
        or not inventory
        or any(not isinstance(text, str) or not text.strip() for text in inventory)
    ):
        raise ValueError("invalid checkpoint trained_prompts inventory")
    trained = {normalized_prompt(text) for text in inventory}
    if any(not text.removeprefix("Reset: ").strip() for text in trained):
        raise ValueError("empty checkpoint trained_prompts instruction")
    if len(trained) != len(inventory):
        raise ValueError("duplicate checkpoint trained_prompts inventory")
    samples = samples_doc.get("samples")
    predictions = prediction_doc.get("records")
    if (
        not isinstance(samples, list)
        or not samples
        or not isinstance(predictions, list)
        or not predictions
    ):
        raise ValueError("sample and prediction rows are required")
    if any(
        not isinstance(sample, dict)
        or not isinstance(sample.get("sample_id"), str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", sample["sample_id"])
        for sample in samples
    ):
        raise ValueError("invalid sample identity")
    by_id = {sample["sample_id"]: sample for sample in samples}
    if len(by_id) != len(samples):
        raise ValueError("duplicate sample identity")
    evidence = (
        recorded_evidence.RecordedEvidence(recorded_evidence_path, samples)
        if recorded_evidence_path is not None
        else None
    )
    if evidence is not None:
        input_bindings.update(evidence.bindings)
        recorded_measurements = True
    rows, identities, verified_inputs = [], set(), set()
    for record in predictions:
        if not isinstance(record, dict):
            raise TypeError("prediction must be an object")
        sample_id, seed = record["sample_id"], record["seed"]
        if (
            not isinstance(sample_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", sample_id)
            or sample_id not in by_id
            or type(seed) is not int
            or not 0 <= seed < 2**32
            or (sample_id, seed) in identities
        ):
            raise ValueError("invalid/repeated prediction identity")
        identities.add((sample_id, seed))
    expected = {(sample_id, seed) for sample_id in by_id for seed in seeds}
    if identities != expected:
        raise ValueError("incomplete sample/seed prediction coverage")
    # Validate the complete identity set before evaluating any synthetic case.
    for record in predictions:
        sample_id, seed = record["sample_id"], record["seed"]
        sample = by_id[sample_id]
        if (
            sample["phase"] not in PHASES
            or record.get("prompt") != sample["prompt"]
            or record.get("effective_prompt") != normalized_prompt(sample["prompt"])
        ):
            raise ValueError("sample phase/prompt mismatch")
        if record.get("source_sample") != sample:
            raise ValueError("model input provenance mismatch")
        if type(sample.get("prompt_in_training")) is not bool:
            raise ValueError("invalid historical server training-prompt label")
        current_prompt_seen = record["effective_prompt"] in trained
        if record.get("prompt_seen_in_training") is not current_prompt_seen:
            raise ValueError("checkpoint training-prompt label mismatch")
        path = sample_path(
            sample, samples_path, runtime, relocated_inputs=relocated_inputs
        )
        if sample_id not in verified_inputs:
            if sha256(path) != sample["npz_sha256"]:
                raise ValueError("NPZ input hash mismatch")
            input_bindings[path] = sample["npz_sha256"]
            with np.load(path, allow_pickle=False) as npz:
                state = np.asarray(npz["state7"])
                if (
                    state.shape != (7,)
                    or not np.isfinite(state).all()
                    or not np.array_equal(
                        state, np.asarray(sample["state7"], dtype=np.float32)
                    )
                ):
                    raise ValueError("recorded state does not match NPZ")
                for key in ("image", "wrist_image"):
                    value = npz[key]
                    if (
                        value.dtype != np.uint8
                        or value.ndim != 3
                        or value.shape[-1] != 3
                    ):
                        raise ValueError("recorded image must be HWC uint8 RGB")
            verified_inputs.add(sample_id)
        raw_actions = record.get("actions")
        if (
            not isinstance(raw_actions, list)
            or len(raw_actions) != 10
            or any(
                not isinstance(action, list)
                or len(action) != 7
                or any(
                    type(value) not in (int, float) or not math.isfinite(value)
                    for value in action
                )
                for action in raw_actions
            )
        ):
            raise ValueError("expected finite numeric 10x7 raw policy output")
        actions = np.asarray(raw_actions, dtype=np.float64)
        if actions.shape != (10, 7) or not np.isfinite(actions).all():
            raise ValueError("expected finite 10x7 raw policy output")
        inference_ms = _finite(record["inference_ms"], "inference_ms")
        if inference_ms < 0:
            raise ValueError("negative inference duration")
        _finite(sample["recorded_wall_time_s"], "recorded_wall_time_s")
        _finite(
            sample["measured_gripper_open_fraction"], "measured_gripper_open_fraction"
        )
        recorded = recorded_audit(
            record,
            sample,
            recorded_measurements=recorded_measurements,
            evidence=evidence,
        )
        if recorded_measurements:
            measurement = recorded["recorded_evidence"]["automatic_measurement"]
            input_bindings[Path(measurement["source_gripper_csv_path"])] = measurement[
                "source_gripper_csv_sha256"
            ]
        logical_ms = recorded["observation"]["captured_ms"]
        decision = recorded["decisions"][0]
        rows.append(
            {
                "sample_id": sample_id,
                "seed": seed,
                "original_prompt": sample["prompt"],
                "effective_prompt": record["effective_prompt"],
                "historical_server_prompt_in_training": sample["prompt_in_training"],
                "current_checkpoint_prompt_in_training": current_prompt_seen,
                "phase": sample["phase"],
                "raw_actions": raw_actions,
                "raw_summary": summarize_action_chunk(actions, sample["state7"]),
                "inference_ms": inference_ms,
                "cold_start": record.get("cold_start") is True,
                "gate": decision,
                "recorded": recorded,
                "synthetic": [
                    synthetic_audit(record, scenario) for scenario in SCENARIOS
                ]
                if cached_audit
                else [],
                "executed_action": None,
                "gate_scope": "all_raw_rows_independently_against_same_saved_observation",
                "clock": {
                    "kind": "recorded_logical_replay_clock",
                    "now_ms": logical_ms,
                    "captured_ms": logical_ms,
                    "real_time_freshness_verified": False,
                },
                "aperture_diagnostic_threshold": None if recorded_measurements else 0.9,
            }
        )
    grouped = {}
    for phase in PHASES:
        phase_rows = [row for row in rows if row["phase"] == phase]
        proposed = sum(row["raw_summary"]["close_proposal_rows"] for row in phase_rows)
        total = sum(row["raw_summary"]["action_count"] for row in phase_rows)
        grouped[phase] = {
            "prediction_count": len(phase_rows),
            "proposed_action_rows": total,
            "proposed_close_rows": proposed,
            "proposed_close_fraction": proposed / total if total else None,
            "first_action_proposes_close": sum(
                row["raw_actions"][0][6] < 0.5 for row in phase_rows
            ),
            "all_rows_propose_close_chunks": sum(
                row["raw_summary"]["all_rows_propose_close"] for row in phase_rows
            ),
        }
    expected = {(sample_id, seed) for sample_id in by_id for seed in seeds}
    if identities != expected or verified_inputs != set(by_id):
        raise ValueError("incomplete sample/seed prediction coverage")
    if any(
        type(runtime.get(key)) is not int or runtime[key] != len(rows)
        for key in ("successful_predictions", "policy_calls")
    ):
        raise ValueError("runtime/prediction count mismatch")
    if any(
        sha256(path) != digest
        for path, digest in {**input_bindings, **source_bindings}.items()
    ):
        raise ValueError("protected input changed during audit")
    decisions = [decision for row in rows for decision in row["recorded"]["decisions"]]
    return (
        {
            "schema": "levi.reset_policy.review.v1",
            "physical_execution": False,
            "closed_loop": False,
            "weights_modified": False,
            "success_rate": None,
            "grasp_improvement_verified": False,
            "boundary": "所有检查仅用于离线技能请求；外部声明未独立认证，模型原始动作和物理执行始终不放行。"
            if recorded_measurements
            else BOUNDARY,
            "sample_count": len(verified_inputs),
            "manifest_sample_count": len(samples),
            "prediction_count": len(rows),
            "seeds": sorted({row["seed"] for row in rows}),
            "by_phase": grouped,
            "new_model_calls": 0,
            "raw_actions_modified": False,
            "input_sha256": {
                str(path): digest for path, digest in input_bindings.items()
            },
            "evaluated_source_sha256": {
                str(path): digest for path, digest in source_bindings.items()
            },
            "relocated_inputs": relocated_inputs,
            "recorded_evidence_mode": "bound_measurements_and_unverified_external_claims"
            if recorded_measurements
            else "legacy_cached_diagnostics",
            "recorded_evidence_independently_verified": False,
            "historical_exact_replay": False,
            "prompt_membership_basis": {
                "historical_server": "sample.prompt_in_training from recorded server metadata",
                "current_checkpoint": "effective_prompt independently matched against runtime.trained_prompts",
                "checkpoint": runtime["checkpoint"],
                "model_role_inferred_from_filename": False,
            },
            "complete_action_audit": {
                "raw_chunks": len(rows),
                "raw_action_rows": len(decisions),
                "recorded_unknown_decisions": sum(
                    d["status"] == "unknown" for d in decisions
                ),
                "synthetic_sequences": sum(len(row["synthetic"]) for row in rows),
                "synthetic_scenarios": list(SCENARIOS) if cached_audit else [],
                "synthetic_facts_are_fixtures": True,
                "feedback_from_saved_actions": False,
            },
            "gate_reasons": dict(Counter(d["reason"] for d in decisions)),
            "gate_allowed_count": sum(d["model_proposal_allowed"] for d in decisions),
            "rows": rows,
            "predictions_sha256": sha256(predictions_path),
            "samples_sha256": sha256(samples_path),
            "runtime_manifest_sha256": sha256(
                predictions_path.parent / "manifest.json"
            ),
            "clock_note": "logical now equals saved observation timestamp; this does not attest current sensor freshness",
            "phase_note": "phases are recorded command transitions, not independently verified contact stages",
        },
        samples_doc,
        runtime,
    )


def _escape(value) -> str:
    return html.escape(str(value), quote=True)


def curve(rows: list[dict]) -> str:
    width, height = 480, 190
    left, right, top, bottom = 40, 462, 16, 155
    all_values = [value[6] for row in rows for value in row["raw_actions"]]
    low, high = min(-0.1, *all_values), max(1.1, *all_values)
    x = lambda index: left + (right - left) * index / 9
    y = lambda value: bottom - (value - low) / (high - low) * (bottom - top)
    parts = [
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="模型原始夹爪动作曲线">'
    ]
    for value in (0, 0.5, 1):
        parts.append(
            f'<line x1="{left}" x2="{right}" y1="{y(value):.2f}" y2="{y(value):.2f}" stroke="#50647a" stroke-dasharray="4 4"/>'
        )
        parts.append(f'<text x="4" y="{y(value) + 4:.2f}">{value:g}</text>')
    for index, row in enumerate(sorted(rows, key=lambda row: row["seed"])):
        points = " ".join(
            f"{x(i):.2f},{y(action[6]):.2f}"
            for i, action in enumerate(row["raw_actions"])
        )
        color = COLORS[index % len(COLORS)]
        parts.append(
            f'<polyline points="{points}" stroke="{color}" fill="none" stroke-width="2.2"/>'
        )
        parts.append(
            f'<text x="{left + index * 115}" y="181" style="fill:{color}">seed {row["seed"]}</text>'
        )
    parts.append('<text x="359" y="181">动作行 0–9</text></svg>')
    return "".join(parts)


def _duration(value):
    return "未记录" if value is None else f"{float(value) / 1000:.3f} s"


def _percentage(value):
    return "—" if value is None else f"{value:.1%}"


def render_report(
    predictions: Path,
    samples: Path,
    output: Path,
    *,
    cached_audit=False,
    relocated_inputs=False,
    recorded_measurements=False,
    recorded_evidence_path: Path | None = None,
) -> dict:
    import cv2

    predictions, samples = predictions.resolve(), samples.resolve()
    analysis, samples_doc, runtime = analyse(
        predictions,
        samples,
        cached_audit=cached_audit,
        relocated_inputs=relocated_inputs,
        recorded_measurements=recorded_measurements,
        recorded_evidence_path=recorded_evidence_path,
    )
    output = output.resolve()
    if output.exists():
        raise FileExistsError("report output already exists; use a new directory")
    if output.is_relative_to(samples.parent) or output.is_relative_to(
        predictions.parent
    ):
        raise ValueError("report output may not overlap protected input directories")
    if recorded_evidence_path is not None and output.is_relative_to(
        recorded_evidence_path.resolve().parent
    ):
        raise ValueError("report output may not overlap protected evidence directory")
    output.mkdir(parents=True)
    image_root = output / "images"
    image_root.mkdir()
    by_id = {sample["sample_id"]: sample for sample in samples_doc["samples"]}
    grouped = defaultdict(list)
    for row in analysis["rows"]:
        grouped[row["sample_id"]].append(row)
    cards = []
    for sample_id, rows in grouped.items():
        sample = by_id[sample_id]
        path = sample_path(sample, samples, runtime, relocated_inputs=relocated_inputs)
        if sha256(path) != sample["npz_sha256"]:
            raise ValueError("input changed during report generation")
        with np.load(path, allow_pickle=False) as data:
            for key, suffix in (("image", "side"), ("wrist_image", "wrist")):
                image = data[key]
                height, width = image.shape[:2]
                scale = min(1.0, 480 / width, 360 / height)
                thumbnail = cv2.resize(
                    image,
                    (round(width * scale), round(height * scale)),
                    interpolation=cv2.INTER_AREA,
                )
                if not cv2.imwrite(
                    str(image_root / f"{sample_id}_{suffix}.jpg"),
                    cv2.cvtColor(thumbnail, cv2.COLOR_RGB2BGR),
                    [cv2.IMWRITE_JPEG_QUALITY, 90],
                ):
                    raise ValueError("failed to save source thumbnail")
        seed_table = "".join(
            f"<tr><td>{row['seed']}</td><td>{row['raw_summary']['first_action_gripper_raw']:.4f}</td>"
            f"<td>{row['raw_summary']['close_proposal_rows']}/10</td>"
            f"<td>{_duration(row['inference_ms'])}</td><td>{_escape(row['gate']['reason'])}</td></tr>"
            for row in sorted(rows, key=lambda row: row["seed"])
        )
        evidence = {
            "source": sample["source"],
            "frame_index": sample["frame_index"],
            "recorded_wall_time_s": sample["recorded_wall_time_s"],
            "state7": sample["state7"],
            "npz_sha256": sample["npz_sha256"],
            "source_hashes": sample["source_hashes"],
            "image_mapping": sample["image_mapping"],
            "gate": rows[0]["gate"],
            "recorded_evidence": rows[0]["recorded"].get("recorded_evidence"),
            "missing_facts": rows[0]["recorded"].get("missing_facts"),
            "clock": rows[0]["clock"],
            "original_prompt": rows[0]["original_prompt"],
            "effective_prompt": rows[0]["effective_prompt"],
            "historical_server_prompt_in_training": rows[0][
                "historical_server_prompt_in_training"
            ],
            "current_checkpoint_prompt_in_training": rows[0][
                "current_checkpoint_prompt_in_training"
            ],
        }
        cards.append(f'''<article class="sample" data-phase="{_escape(sample["phase"])}" data-id="{_escape(sample_id.lower())}">
<div class="sample-head"><span class="phase">{PHASES[sample["phase"]]}</span><span>录制 t={sample["recorded_elapsed_s"]:.3f} s · 帧 {sample["frame_index"]}</span></div>
<h2>{_escape(sample["prompt"])}</h2><p class="mono muted">{_escape(sample_id)}</p>
<div class="images"><figure><img loading="lazy" src="images/{sample_id}_side.jpg" alt="侧相机录制帧"><figcaption>侧相机 · 原录制 RGB</figcaption></figure>
<figure><img loading="lazy" src="images/{sample_id}_wrist.jpg" alt="腕部相机录制帧"><figcaption>腕部相机 · 原录制 RGB</figcaption></figure></div>
<div class="measurements"><span>命令开度 <b>{sample["commanded_gripper_open_fraction"]:.3f}</b></span><span>实测开度 <b>{sample["measured_gripper_width_m"] * 1000:.2f} mm</b></span><span>历史录制服务训练清单：<b>{"见过" if rows[0]["historical_server_prompt_in_training"] else "未见过"}</b></span><span>本次 checkpoint 训练清单：<b>{"见过" if rows[0]["current_checkpoint_prompt_in_training"] else "未见过"}</b></span></div>
<p class="muted">原句保留；本次有效指令：{_escape(rows[0]["effective_prompt"])}。两份训练清单分别核验，不据文件名推断模型角色。</p>
{curve(rows)}<p class="muted">原始输出 &lt;0.5 表示闭爪提议；曲线不代表实际执行或物体接触。</p>
<table><thead><tr><th>Seed</th><th>首动作夹爪</th><th>闭爪提议行</th><th>原推理耗时</th><th>逐行证据检查原因（10行）</th></tr></thead><tbody>{seed_table}</tbody></table>
<p class="blocked">未执行 · 当前检查：{_escape(rows[0]["gate"]["reason"])} · 缺失事实：{_escape(", ".join(rows[0]["recorded"].get("missing_facts", ["empty_verified", "approach_verified", "holding_verified"])))}。外部审核声明不代表独立验证。</p>
<details><summary>查看来源、哈希与检查证据</summary><pre>{_escape(json.dumps(evidence, ensure_ascii=False, indent=2))}</pre></details></article>''')
    phase_rows = "".join(
        f"<tr><td>{PHASES[phase]}</td><td>{row['prediction_count']}</td>"
        f"<td>{row['proposed_close_rows']}/{row['proposed_action_rows']}</td>"
        f"<td>{_percentage(row['proposed_close_fraction'])}</td>"
        f"<td>{row['first_action_proposes_close']}</td><td>{row['all_rows_propose_close_chunks']}</td></tr>"
        for phase, row in analysis["by_phase"].items()
    )
    html_text = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Reset policy · 离线观测对照</title><style>
:root{{color-scheme:dark;font-family:system-ui,-apple-system,"Noto Sans SC",sans-serif;background:#0b111a;color:#e3ebf5}}body{{max-width:1500px;margin:auto;padding:28px;overflow-wrap:anywhere}}h1{{font-size:32px;margin-bottom:8px}}h2{{font-size:18px;line-height:1.5}}a{{color:#74d8ed}}p{{line-height:1.7}}.muted,figcaption{{color:#9cacbf;font-size:13px}}.mono,pre{{font-family:ui-monospace,monospace;overflow-wrap:anywhere}}.banner,.metrics,.summary,.toolbar{{padding:18px;border:1px solid #33455c;border-radius:12px;margin:18px 0;background:#121d2b}}.banner{{border-color:#b28a42;background:#2a2217}}.metrics,.measurements,.sample-head{{display:flex;gap:24px;flex-wrap:wrap;justify-content:space-between}}.metrics b{{display:block;font-size:26px}}.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,560px),1fr));gap:20px}}.sample{{padding:20px;border-radius:14px;background:#121c29;border:1px solid #2d3d51}}.sample[hidden]{{display:none}}.phase{{color:#81ddeb;font-weight:650}}.images{{display:grid;grid-template-columns:1fr 1fr;gap:10px}}figure{{margin:0}}img{{width:100%;border-radius:7px;background:#070c11}}figcaption{{padding:6px 0}}svg{{display:block;width:100%;margin-top:14px;background:#0c1520;border-radius:8px}}svg text{{font-size:11px;fill:#a9bbcf}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{padding:10px 7px;border-bottom:1px solid #304157;text-align:left}}.measurements{{font-size:13px;margin-top:12px}}.blocked{{font-size:13px;color:#f0c06c}}details{{margin-top:12px}}pre{{font-size:11px;white-space:pre-wrap;background:#0b131e;padding:14px;border-radius:7px}}select,input{{background:#0b131e;color:#e3ebf5;border:1px solid #45617b;border-radius:6px;padding:9px;max-width:100%}}.toolbar label{{margin-right:18px}}@media(max-width:600px){{body{{padding:14px}}h1{{font-size:25px}}th,td{{font-size:11px;padding:7px 3px}}}}
</style><header><p class="phase">已保存的真实 checkpoint 输出 · 录制观测 · 无硬件执行</p><h1>Reset policy 离线观测对照</h1><p>检查原始模型是否提议闭爪，以及 re-grasp harness 是否会因缺少证据而拒绝执行。没有生成受控动作后的新画面或新轨迹。</p></header>
<div class="banner"><strong>{_escape(analysis["boundary"])}</strong><p>“未放行”不是优化成功率。闭爪命令和很小的实测开度都不能证明持物。这里使用录制时钟进行逻辑回放，不证明当前传感器新鲜度。证据模式：{_escape(analysis["recorded_evidence_mode"])}；自动测量、外部审核声明与合成 fixture 分开记录，外部声明没有独立认证。</p></div>
<div class="metrics"><span>观测样本<b>{analysis["sample_count"]} / {analysis["manifest_sample_count"]}</b></span><span>复用的模型动作块<b>{analysis["prediction_count"]}</b></span><span>固定 seed<b>{_escape(", ".join(map(str, analysis["seeds"])))}</b></span><span>物理执行<b>0</b></span></div>
<section class="summary"><h2>按录制命令切换阶段汇总</h2><p class="muted">阶段由历史开闭命令定义，不是独立验证的接触阶段。“闭爪比例”仅统计模型提议的 action 行。</p><table><thead><tr><th>观测阶段</th><th>动作块数</th><th>闭爪提议 / 全部行</th><th>比例</th><th>首动作闭爪块</th><th>整块闭爪</th></tr></thead><tbody>{phase_rows}</tbody></table></section>
<section class="summary"><h2>完整动作检查</h2><p>{analysis["complete_action_audit"]["raw_chunks"]} 个原始动作块，{analysis["complete_action_audit"]["raw_action_rows"]} 行独立检查，{analysis["complete_action_audit"]["recorded_unknown_decisions"]} 行保留 unknown。每行使用同一保存观测，不构成顺序反馈。新增模型调用 0；成功率 null；未验证抓取改善。</p><p>显式合成序列 {analysis["complete_action_audit"]["synthetic_sequences"]} 例；合成事实属于 fixture，不是原始动作产生的实测效果，也不是闭环。完整逐行检查和序列 trace 见 <a href="analysis.json">analysis.json</a>。</p></section>
<section class="summary"><h2>运行成本与证据范围</h2><p>权重加载：{_duration(runtime.get("load_ms"))}；首调用（含冷启动）：{_duration(runtime.get("cold_inference_ms"))}；暖调用中位数：{_duration(runtime.get("warm_median_ms"))}；暖调用最大值：{_duration(runtime.get("warm_max_ms"))}。</p><p class="muted">这些数值来自保存的推理记录，不是本次审计耗时；本次新增模型调用为 0。没有在线控制或闭环成功率。LLM 调用：{_escape(runtime.get("llm_calls", "未记录"))}；token：未提供（不按 0 计）。</p><p>模型：{_escape(runtime.get("model", "未记录"))} · checkpoint step {_escape(runtime.get("checkpoint_step", "未记录"))} · 权重未修改。</p><p><a href="analysis.json">原始提议＋证据检查结果</a> · <a href="predictions.json">原始模型输出</a> · <a href="policy_manifest.json">模型与耗时记录</a> · <a href="samples.json">输入来源与哈希</a></p></section>
<div class="toolbar"><label>观测阶段 <select id="phase"><option value="all">全部</option>{"".join(f'<option value="{phase}">{label}</option>' for phase, label in PHASES.items())}</select></label><label>筛选样本 <input id="search" placeholder="eggplant / watermelon / demo_0000"></label><span id="count"></span></div>
<main class="cards">{"".join(cards)}</main><footer><p class="muted">保留全部模型输出和未知状态。没有独立空爪、抓取位和物体随动证据时，harness 不发开爪／闭爪技能，也不放行整个模型动作。</p></footer>
<script>const phase=document.querySelector('#phase'),search=document.querySelector('#search'),cards=[...document.querySelectorAll('.sample')];function filter(){{let n=0;for(const c of cards){{const show=(phase.value==='all'||c.dataset.phase===phase.value)&&c.dataset.id.includes(search.value.trim().toLowerCase());c.hidden=!show;if(show)n++;}}document.querySelector('#count').textContent=n+' 个样本';}}phase.addEventListener('change',filter);search.addEventListener('input',filter);filter();</script></html>"""
    bindings = {**analysis["input_sha256"], **analysis["evaluated_source_sha256"]}
    if any(sha256(Path(path)) != digest for path, digest in bindings.items()):
        raise ValueError("protected input or evaluated source changed during rendering")
    atomic_json(output / "analysis.json", analysis)
    shutil.copyfile(predictions, output / "predictions.json")
    shutil.copyfile(
        predictions.parent / "manifest.json", output / "policy_manifest.json"
    )
    shutil.copyfile(samples, output / "samples.json")
    (output / "index.html").write_text(html_text)
    return analysis


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--cached-audit",
        action="store_true",
        help="audit all cached rows plus twelve explicit synthetic evidence sequences; no model calls",
    )
    parser.add_argument(
        "--recorded-measurements",
        action="store_true",
        help="emit bound numeric measurements and typed unknown aperture facts without choosing hardware thresholds",
    )
    parser.add_argument(
        "--recorded-evidence",
        type=Path,
        help="strict proof-hash-bound external review sidecar; implies --recorded-measurements; claims remain unverified",
    )
    parser.add_argument(
        "--relocated-inputs",
        action="store_true",
        help="explicitly map archived NPZ paths relative to the saved manifest into --samples directory; all hashes remain required",
    )
    args = parser.parse_args()
    result = render_report(
        args.predictions,
        args.samples,
        args.output,
        cached_audit=args.cached_audit,
        relocated_inputs=args.relocated_inputs,
        recorded_measurements=args.recorded_measurements,
        recorded_evidence_path=args.recorded_evidence,
    )
    print(
        f"review page: {args.output / 'index.html'} ({result['prediction_count']} proposals, no physical execution)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
