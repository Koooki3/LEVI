# AGENTS.md — LEVI

- Reply in Chinese; keep code, commands and identifiers verbatim. (`docs/AGENTS.md` is product docs, not repo rules.)
- Never connect to robot ports (5000, 5001, 5100, 7470, 8000, 8010), query ROS, read secrets/keys, or mutate `.state`/source data. Push only via `lab/levi-hub/deploy_push.sh`.
- Write real-dependency tests (no mocks); verify via `scripts/select_tests.py`, `scripts/check_norms.py`, and `scripts/negative_control.py` under `nice -n 19 taskset -c 0-3`.
