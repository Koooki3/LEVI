import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_standalone_regen_deploy_sample_matches_committed_sample():
    # MARVEL0-REGEN-DEPLOY-READS-MACHINE-1211: running regen_deploy_sample directly without pytest's
    # forbid_real_machine fixture must still install the real-machine guard and match the committed SAMPLE.
    script = (
        "import sys; sys.path.insert(0, 'tests/marvel0'); "
        "import regen_deploy_sample as r; "
        "assert r.build() == r.SAMPLE.read_text(), 'standalone build drifted from SAMPLE'"
    )
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
