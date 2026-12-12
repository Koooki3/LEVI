# AGENTS.md — LEVI

Modified for LEVI (2026); see NOTICE and docs/UPSTREAM.md. Holds only what a check cannot enforce (blinded
ablation, 2026-12-11); a rule a test, lint or guard can carry goes there, not here. `scripts/agent_guard.py`
and CI enforce the rest for hooked agents. In the maintainer's workspace read `lab/AGENTS.md` first.

- Reply to the maintainer in Chinese; code, commands and identifiers as they are; docs are bilingual.
- Never connect to robot ports 5000, 5001, 5100, 7470, 8000, 8010 or query ROS; anything that can move the
  robot needs the user's request in this session, and a person accepts it.
- Never read tokens, `.env` values, the human key or auth files; human-only actions stay with a person.
- Source data and the product `.state` are read-only; ask before deleting user data; no `--force`
  without the user's word. Push only through `lab/levi-hub/deploy_push.sh`.
- One change per branch in `lab/worktrees/<topic>`; small commits ending with
  `Co-authored-by: Koooki3 <michaelwangzihao@gmail.com>`.
- Verify before you claim: run what `python3 scripts/select_tests.py` lists (`scripts/dev-env.sh` makes the
  `.venv`). A fix needs a regression test; a user-facing capability or `LEVI_*` setting needs bilingual docs
  (`uv run levi docs check`). Never weaken a test; name failures you did not fix.
- Code: cohesive modules, linear control flow, state and parameters passed explicitly, defaults only on
  user-facing interfaces; a comment gives a reason, never a restatement. Tests run real code and helper
  services, no mocks or patching; fakes of robot, GPU or remote services come in as parameters; documented
  workflows get end-to-end tests. CI's `scripts/check_norms.py` holds changed files to this;
  `scripts/negative_control.py` shows a regression test fails on the old code.
- Heavy checks run under `nice -n 19 taskset` on at most 4 cpus, and wait while the arm controller drives the arm.
- GPU: `nvidia-smi` first; never evict someone else's job. Explicit pauses stay paused.
