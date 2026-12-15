# AGENTS.md — LEVI

- Reply in Chinese; keep code, commands and identifiers verbatim. (`docs/AGENTS.md` is product docs; read `lab/AGENTS.md` on the lab host.)
- Never touch robot ports (5000/5001/5100/7470/8000/8010), ROS, secrets, or `.state`; wait while the arm moves, check `nvidia-smi`, respect pauses. Push via `lab/levi-hub/deploy_push.sh`.
- Write 0-mock tests; verify via `select_tests.py`, `check_norms.py`, `negative_control.py` under `nice -n 19 taskset -c 0-3`.
