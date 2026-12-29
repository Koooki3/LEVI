---
name: engineering-workflow
description: "LEVI project-level EI CLI wrapper (ewk/lifecycle/contrast/review_bundle)."
---

# LEVI Project EI

- Route: `python3 .claude/skills/engineering-workflow/scripts/ewk.py route --files-from - --task-type <type>`
- Run/check: `ewk.py run --evidence <file> --id <id> -- <cmd>` then `ewk.py check --evidence <file> --require <ids>`
- Guards/review: `ewk.py guard`, `lifecycle.py inspect --event start|gate`, `contrast.py`, `review_bundle.py`
