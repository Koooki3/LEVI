# INV-26: marvel0 replay idempotency across done/sent/unknown and fingerprint conflict refusal.
import pytest

from levi.marvel0 import record, run


def _make_sup(tmp_path):
    host = run.Host(
        run_lock_path=lambda: tmp_path / "run.lock",
        arm_lock_path=lambda: tmp_path / "arm.lock",
        hosted_aeri=lambda: {"alive": False, "state": "idle"},
        deploy_view=lambda: {"services": []},
    )
    return run.Supervisor(
        host, site_loader=lambda: {"run_enabled": False}, workspace=tmp_path
    )


def test_inv26_replayed_outcomes_idempotent_across_all_states_and_fingerprints(
    tmp_path,
):
    sup = _make_sup(tmp_path)
    req_dir = tmp_path / "marvel0" / "run"
    (req_dir / "requests").mkdir(parents=True, exist_ok=True)
    fp = "fp-inv26"
    record.put_request(
        req_dir,
        "req-done",
        {"status": "done", "fingerprint": fp, "answer": {"ok": True, "ended": True}},
    )
    record.put_request(req_dir, "req-sent", {"status": "sent", "fingerprint": fp})
    record.put_request(req_dir, "req-unknown", {"status": "unknown", "fingerprint": fp})

    for locked in (False, True):
        done_ans = sup._replayed(req_dir, "req-done", fp, locked=locked)
        assert done_ans == {"ok": True, "ended": True, "replayed": True}

    for req_id in ("req-sent", "req-unknown"):
        assert sup._replayed(req_dir, req_id, fp, locked=False) is None
        locked_ans = sup._replayed(req_dir, req_id, fp, locked=True)
        assert locked_ans["replayed"] is True
        assert locked_ans["done"] == "unknown"
        assert locked_ans["reason"]["code"] == "request_incomplete"

    for req_id in ("req-done", "req-sent", "req-unknown"):
        for locked in (False, True):
            with pytest.raises(run.Refuse) as exc:
                sup._replayed(req_dir, req_id, "other-fp", locked=locked)
            assert exc.value.code == "request_id_used"

    assert sup._replayed(req_dir, "req-fresh", fp, locked=True) is None
