"""Exit ordering on the fake FR3 entry; no hardware, network or service tools."""

import signal
from types import SimpleNamespace

import pytest
from test_fr3_subtask_entry import (  # noqa: F401 - imported autouse network/arm-lock guard
    no_network,
    subtask_rig,
)

from levi.automatic import fr3_media, fr3_run, rollouts
from levi.automatic.journal import Journal
from levi.automatic.state_machine import MotionToken


def exit_rig(
    tmp_path, monkeypatch, *, original=None, scan_error=None, revoke_error=None
):
    rig, _, _ = subtask_rig(tmp_path, monkeypatch)
    log, box = [], {}
    revoke = fr3_run.sm.MotionFence.revoke
    orch_close = fr3_run.Orchestrator.close
    recorder_close = fr3_media.Recorder.close
    env_close = rig.modules[2].RobotEnv.close
    note = Journal.note

    def run(orch):
        box["orch"] = orch
        # A late token must be revoked before any derived I/O starts. All
        # adapters are fakes and no operation uses this token to send motion.
        orch.fence.issue(
            MotionToken(
                run_id=orch.config.run_id,
                transaction_id="exit-fixture",
                control_epoch=1,
                kind="policy_steps",
                episode_id="exit-fixture",
                policy_epoch=0,
                expires_mono_ns=10**30,
            )
        )
        log.clear()
        if original is not None:
            raise original
        return "COMPLETED"

    def logged_revoke(fence):
        if "orch" in box:
            log.append("revoke")
            if revoke_error is not None:
                raise revoke_error
        return revoke(fence)

    def scan(*_):
        log.append("scan")
        assert box["orch"].fence.current is None
        if scan_error is not None:
            raise scan_error

    def logged_note(journal, code, *args, **kwargs):
        if code == "rollouts_write_failed":
            log.append("rollouts_note")
        return note(journal, code, *args, **kwargs)

    def close_orch(orch):
        log.append("orch_close")
        return orch_close(orch)

    def close_recorder(recorder):
        log.append("recorder_close")
        return recorder_close(recorder)

    def close_env(env):
        log.append("env_close")
        return env_close(env)

    monkeypatch.setattr(fr3_run.Orchestrator, "run", run)
    monkeypatch.setattr(fr3_run.sm.MotionFence, "revoke", logged_revoke)
    monkeypatch.setattr(rollouts, "write_rollouts", scan)
    monkeypatch.setattr(Journal, "note", logged_note)
    monkeypatch.setattr(fr3_run.Orchestrator, "close", close_orch)
    monkeypatch.setattr(fr3_media.Recorder, "close", close_recorder)
    monkeypatch.setattr(rig.modules[2].RobotEnv, "close", close_env)
    return rig, log, box


def execute(rig):
    return fr3_run.execute(rig.job, rig.binding, load_modules=lambda _: rig.modules)


def test_revoke_precedes_scan_which_precedes_journal_and_recorder_close(
    tmp_path, monkeypatch
):
    rig, log, box = exit_rig(tmp_path, monkeypatch)
    assert execute(rig) == "COMPLETED"
    assert log == ["revoke", "scan", "orch_close", "recorder_close", "env_close"]
    assert box["orch"].fence.current is None
    assert "shutdown" in rig.services.calls


@pytest.mark.parametrize("scan_kind", [RuntimeError, KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("original_kind", [None, RuntimeError, KeyboardInterrupt])
def test_derived_failure_preserves_original_exit_and_finishes_cleanup(
    tmp_path, monkeypatch, scan_kind, original_kind
):
    original = original_kind("original run error") if original_kind else None
    rig, log, box = exit_rig(
        tmp_path,
        monkeypatch,
        original=original,
        scan_error=scan_kind("derived failure"),
    )
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    if original is None:
        assert execute(rig) == "COMPLETED"
    else:
        with pytest.raises(original_kind) as caught:
            execute(rig)
        assert caught.value is original
    assert log == [
        "revoke",
        "scan",
        "rollouts_note",
        "orch_close",
        "recorder_close",
        "env_close",
    ]
    assert box["orch"].fence.current is None
    assert "shutdown" in rig.services.calls
    assert all(signal.getsignal(sig) == previous for sig, previous in handlers.items())


@pytest.mark.parametrize("original_kind", [None, RuntimeError])
def test_failed_revocation_skips_derived_scan_but_attempts_remaining_closes(
    tmp_path, monkeypatch, original_kind
):
    original = original_kind("original") if original_kind else None
    failure = RuntimeError("revoke failed")
    rig, log, _ = exit_rig(
        tmp_path, monkeypatch, original=original, revoke_error=failure
    )
    with pytest.raises(RuntimeError) as caught:
        execute(rig)
    assert caught.value is (original if original is not None else failure)
    assert log == ["revoke", "orch_close", "recorder_close", "env_close"]
    assert "shutdown" in rig.services.calls


@pytest.mark.parametrize("failure_site", ["auth", "note", "format"])
@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit, GeneratorExit])
def test_derived_failure_diagnostics_cannot_escape(
    tmp_path, monkeypatch, failure_site, interrupt
):
    def interrupted(*_args, **_kwargs):
        raise interrupt("diagnostic interrupted")

    class ScanError(RuntimeError):
        def __str__(self):
            if failure_site == "format":
                interrupted()
            return "scan failed"

    def scan(*_args):
        raise ScanError()

    monkeypatch.setattr(rollouts, "write_rollouts", scan)
    orch = SimpleNamespace(
        journal=SimpleNamespace(
            note=interrupted if failure_site == "note" else lambda *a, **k: None
        ),
        _auth=interrupted if failure_site == "auth" else dict,
    )
    assert fr3_run.keep_rollouts(orch, tmp_path / "run", tmp_path / "rollouts") is None
