# AGENTS.md — LEVI

Modified for LEVI (2026); see NOTICE and docs/UPSTREAM.md. Kept to what a check cannot enforce, by a blinded
ablation (maintainer workspace: `lab/levi-hub/reports/instruction-ablation-20261211/`); do not add rules here that a
test, lint or guard could carry.

Rules a check cannot make for you. Mechanical rules are enforced, not written here: `scripts/agent_guard.py`
(refuses robot ports, `pkill -f`, dev servers, npm/yarn, pushes outside `lab/levi-hub/deploy_push.sh`, `.env`, blind
gold sets, other people's folders, writes to source data and the product `.state`), `ewk.py guard` and CI.

- Reply to the maintainer in Chinese; code, commands and identifiers stay as they are; docs are bilingual.
- Anything that can move the robot needs the user's request in this session, and a person accepts it.
- Source data and the product `.state` are read-only: write derived output to a new directory; ask before
  deleting user data; never use `--force` without the user's word.
- One change per branch in `lab/worktrees/<topic>` (`git worktree add lab/worktrees/<topic> -b <feat|fix|docs>/<topic> main`);
  small commits ending with `Co-authored-by: Koooki3 <michaelwangzihao@gmail.com>` (push_guard checks it).
- Verify before you claim: `python3 scripts/select_tests.py` lists the tests a diff reaches; run them
  (`scripts/dev-env.sh` makes the worktree's `.venv`). A fix comes with a regression test that fails without it;
  a new user-facing capability or `LEVI_*` setting needs bilingual docs (`uv run levi docs check`).
  Never weaken a test to pass; name failures you did not fix.
- Heavy checks (build, `bun run validate`, a whole test directory) run under `nice -n 19 taskset -c 0-3`.
- GPU: look at `nvidia-smi` first and never evict someone else's job. Explicit pauses stay paused until the user lifts them.
- In the maintainer's workspace, ops procedures (start, restart, leases, push) are in `lab/AGENTS.md`.
