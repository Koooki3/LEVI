---
name: engineering-workflow
description: "LEVI project-level EI CLI wrapper (ewk.py / lifecycle.py) for risk routing, evidence-bound runs, and repository guards."
---

# LEVI Project EI

- Route: `python3 .claude/skills/engineering-workflow/scripts/ewk.py route --files-from - --task-type <type>`
- Run & verify: `ewk.py run --evidence <file> --id <id> -- <cmd>` then `ewk.py check --evidence <file> --require <ids>`
- Guards: `ewk.py guard` and `lifecycle.py inspect --event start` / `gate`
