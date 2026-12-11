"""Build file-only recorded timelines and injected production-contract reviews."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from levi.automatic.recorded_sequence import build_recorded_sequence
from levi.marvel0.reset_harness_review import REVIEW_ID, validate_review


def _json(path, value):
    if path.exists():
        raise FileExistsError(path)
    temporary = path.with_suffix(path.suffix + ".partial")
    with temporary.open("x") as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        # A hard link fails if ``path`` appeared meanwhile; rename would replace it.
        os.link(temporary, path)
    finally:
        temporary.unlink()


def _no_links(path):
    path = Path(path).absolute()
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError("output path must not contain symbolic links")
    return path


def publish_review(workspace: Path, review: dict):
    """Explicit local publication; never overwrites an existing review ID."""
    review = validate_review(review)
    root = _no_links(workspace) / "offline-reset-harness" / "reviews"
    root = _no_links(root)
    root.mkdir(parents=True, exist_ok=True)
    target = root / review["review_id"]
    target.mkdir(exist_ok=False)
    _json(target / "review.json", review)
    return target


def review_document(sequence, contracts, *, review_id, predictions=None):
    if not REVIEW_ID.fullmatch(review_id):
        raise ValueError("invalid review ID")
    episodes, all_missing = [], set()
    for episode in sequence["episodes"]:
        missing = sorted(
            {name for frame in episode["frames"] for name in frame["missing_facts"]}
        )
        all_missing.update(missing)
        changes, previous = [], None
        for frame in episode["frames"]:
            command = frame["measurements"]["last_gripper_command"]
            if command != previous:
                changes.append(
                    {
                        "frame": frame["frame_index"],
                        "stage": "recorded_command",
                        "reason": str(command),
                        "source": "original_gripper_csv",
                    }
                )
                previous = command
        episodes.append(
            {
                "episode_id": episode["episode_id"],
                "frames": len(episode["frames"]),
                "clock_gaps": [
                    {
                        "after_frame": gap["after_frame_index"],
                        "before_frame": gap["before_frame_index"],
                        "delta_ms": gap["duration_s"] * 1000,
                        "source": "original_csv_wall_clock",
                    }
                    for gap in episode["gaps"]
                ],
                "breakpoints": changes,
                "unknown": missing,
                "source_hashes": [
                    {"name": name, "sha256": digest}
                    for name, digest in sorted(episode["source_hashes"].items())
                ],
            }
        )
    checks = []
    for report in contracts:
        if (
            report.get("schema") != "levi.reset_policy.offline_contract.v1"
            or report.get("physical_execution") is not False
        ):
            raise ValueError("invalid contract report")
        for item in report["checks"]:
            checks.append(
                {
                    "id": report["scenario"] + ":" + item["name"],
                    "status": "pass" if item["passed"] is True else "fail",
                    "source": "production_code_with_injected_io",
                    "reason": item["name"],
                }
            )
    used = bool(contracts) and all(
        report.get("production_contract_used") for report in contracts
    )
    status = (
        "pass"
        if used and all(report["passed"] for report in contracts)
        else "fail"
        if contracts
        else "unknown"
    )
    calls = {
        "count": 0,
        "total_elapsed_ms": 0.0,
        "source": "no_saved_policy_predictions_supplied",
    }
    if predictions is not None:
        # Sequence construction has already checked the runtime/sample binding.
        values = json.loads(Path(predictions).read_text())["records"]
        calls = {
            "count": len(values),
            "total_elapsed_ms": sum(item["inference_ms"] for item in values),
            "source": "saved_checkpoint_inference_records_not_new_calls_by_this_report",
        }
    return validate_review(
        {
            "schema": "levi.reset_harness.review.v1",
            "review_id": review_id,
            "execution_mode": "offline",
            "physical_execution": False,
            "created_at": datetime.now(UTC).isoformat(),
            "recorded": {
                "source": "recorded_data",
                "frames": sequence["coverage"]["frame_count"],
                "episodes": episodes,
                "unknown": sorted(all_missing),
            },
            "contract": {
                "source": "production_injected_io" if used else "fixture",
                "status": status,
                "production_contract_used": used,
                "checks": checks,
            },
            "policy_calls": calls,
            "limits": [
                "Recorded measurements are historical observations, not feedback after newly proposed actions.",
                "Contract checks use real policy/orchestrator code with synthetic observations, actions and injected I/O.",
                "No physical success, verified holding, grasp geometry or hardware permission is established.",
                "File hashes bind bytes; external review claims are not authenticated ground truth.",
                "The production reset_policy=true entry remains disabled; this report grants no execution permission.",
            ],
        }
    )


def render_index(review, output):
    parts = []
    for episode in review["recorded"]["episodes"]:
        gaps = (
            ", ".join(
                f"{g['after_frame']} → {g['before_frame']}: {g['delta_ms'] / 1000:.3f} s"
                for g in episode["clock_gaps"]
            )
            or "none / 无"
        )
        rows = "".join(
            f"<tr><td>{point['frame']}</td><td>{html.escape(point['reason'])}</td></tr>"
            for point in episode["breakpoints"]
        )
        parts.append(
            f"<section><h2>{html.escape(episode['episode_id'])}</h2><p>{episode['frames']} frames / 帧 · gaps / 断点：{html.escape(gaps)}</p><p>Unknown / 未验证：{html.escape(', '.join(episode['unknown']))}</p><table><tr><th>Frame / 帧</th><th>Recorded command / 原命令</th></tr>{rows}</table></section>"
        )
    checks = "".join(
        f"<li>{html.escape(c['id'])}: {c['status']}</li>"
        for c in review["contract"]["checks"]
    )
    limits = "".join(f"<li>{html.escape(value)}</li>" for value in review["limits"])
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Offline reset contract / 离线复位契约</title><style>body{{background:#111923;color:#e3ecf5;font:16px/1.65 system-ui;max-width:1100px;margin:auto;padding:24px;overflow-wrap:anywhere}}section{{background:#1b2836;padding:20px;margin:20px 0;border-radius:12px}}a{{color:#87d9ff}}td,th{{text-align:left;padding:6px 18px 6px 0}}@media(max-width:600px){{body{{padding:10px}}section{{padding:12px}}}}</style><h1>离线复位：连续录制与生产策略契约</h1><p>Recorded frames / 录制帧：{review["recorded"]["frames"]} · Saved checkpoint calls / 保存的策略调用：{review["policy_calls"]["count"]} · Software contract / 软件契约：{review["contract"]["status"]}</p><p>这是原始录制测量与注入 I/O 的软件检查。没有执行新的机器人动作，也没有验证物理抓取成功。</p><p><a href="sequence.json">完整连续测量与逐帧证据</a> · <a href="review.json">网页报告文档</a> · <a href="contracts.json">生产代码契约检查</a></p>{"".join(parts)}<section><h2>Contract checks / 契约检查</h2><ul>{checks}</ul></section><section><h2>Evidence limits / 证据范围</h2><ul>{limits}</ul></section></html>"""
    (output / "index.html").write_text(page)


def _worker(scenario, output):
    from levi.automatic.offline_worker import disable_network

    disable_network()
    from levi.automatic.offline_policy_contract import run_contract_scenario

    report = run_contract_scenario(output, scenario=scenario)
    return 0 if report["passed"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path)
    parser.add_argument("--predictions", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--review-id", default="recorded-reset-contract")
    parser.add_argument("--contracts", action="store_true")
    parser.add_argument("--publish-workspace", type=Path)
    parser.add_argument("--worker-scenario", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker_scenario is not None:
        return _worker(args.worker_scenario, args.output)
    if args.samples is None:
        parser.error("--samples is required")
    output = _no_links(args.output)
    # Reject source/output overlap before generating anything.
    sources = json.loads(args.samples.read_text())["samples"]
    destinations = [output]
    if args.publish_workspace is not None:
        destinations.append(_no_links(args.publish_workspace))
    for given in (args.samples, args.predictions):
        if given is not None and any(
            Path(given).resolve().is_relative_to(destination.resolve())
            for destination in destinations
        ):
            raise ValueError("input files must lie outside the output directories")
    for sample in sources:
        source = Path(sample["source"]).resolve()
        if any(
            destination.is_relative_to(source) or source.is_relative_to(destination)
            for destination in destinations
        ):
            raise ValueError("source and output must be disjoint")
    if output.exists():
        raise FileExistsError("use a new output directory")
    if not REVIEW_ID.fullmatch(args.review_id):
        raise ValueError("invalid review ID")
    sequence = build_recorded_sequence(args.samples, predictions=args.predictions)
    output.mkdir(parents=True, exist_ok=False)
    _json(output / "sequence.json", sequence)
    contracts = []
    if args.contracts:
        from levi.automatic.offline_policy_contract import SCENARIOS

        env = dict(os.environ, CUDA_VISIBLE_DEVICES="", PYTHONDONTWRITEBYTECODE="1")
        for scenario in SCENARIOS:
            target = output / "contract_runs" / scenario
            command = [
                sys.executable,
                "-B",
                str(Path(__file__).resolve()),
                "--worker-scenario",
                scenario,
                "--output",
                str(target),
            ]
            try:
                with (output / f"contract_{scenario}.log").open("x") as log:
                    result = subprocess.run(
                        command,
                        env=env,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        timeout=120,
                        check=False,
                    )
                report_path = target / "report.json"
                if result.returncode not in (0, 1) or not report_path.is_file():
                    raise RuntimeError(
                        f"contract worker failed without a valid report: {scenario}"
                    )
                report = json.loads(report_path.read_text())
                if (result.returncode == 0) != (report.get("passed") is True):
                    raise ValueError("contract worker outcome mismatch")
                contracts.append(report)
            except (
                OSError,
                ValueError,
                RuntimeError,
                subprocess.TimeoutExpired,
            ) as error:
                _json(
                    output / "completion.json",
                    {
                        "generated": False,
                        "physical_execution": False,
                        "contract_status": "fail",
                        "failed_scenario": scenario,
                        "error_type": type(error).__name__,
                        "completed_scenarios": [item["scenario"] for item in contracts],
                    },
                )
                raise

    review = review_document(
        sequence, contracts, review_id=args.review_id, predictions=args.predictions
    )
    _json(output / "contracts.json", contracts)
    _json(output / "review.json", review)
    render_index(review, output)
    protected = sequence["provenance"]["input_sha256"]
    if any(
        hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest
        for path, digest in protected.items()
    ):
        raise ValueError("protected input changed during report generation")
    if args.publish_workspace is not None:
        publish_review(args.publish_workspace, review)
    _json(
        output / "completion.json",
        {
            "generated": True,
            "physical_execution": False,
            "contract_status": review["contract"]["status"],
            "source_inputs_unchanged": True,
        },
    )
    print(
        json.dumps(
            {
                "report": str(output / "index.html"),
                "frames": review["recorded"]["frames"],
                "contract_status": review["contract"]["status"],
            }
        )
    )
    return 1 if review["contract"]["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
