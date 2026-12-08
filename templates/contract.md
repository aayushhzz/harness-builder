# Contract

goal: <GOAL>
output: <OUTPUT>
spec: specs/ (cover every open SPEC-### this unit touches)
evals: harness/evals/cases.jsonl (dev score must not drop; see harness/loop/evals.py)
checkpoint: harness/checkpoint.json (save at every step; resume with harness/loop/checkpoint.py resume)

scope:
- <SCOPE_GLOB>
- harness/PROGRESS.md (the builder records decisions and status here)

never:
- <NEVER_GLOB>
- harness/** except harness/PROGRESS.md
- specs/** (change them only through harness/loop/spec.py)

done_when:
- Every spec in specs/ that this contract covers reads `status: done`, and `python3 harness/loop/spec.py --root . ready` exits 0.
- `harness/checks.sh` exits 0.
- Nothing in the never list changed (check with git diff or file timestamps).

This file is not ticked by the builder. Done is decided by the two commands above.
Each spec's test must fail when the spec is created (`spec.py new` refuses otherwise) and pass before `spec.py done` ticks it.

tools:
- <TOOL_1>

retry_cap: 2
budget_minutes: <BUDGET_MINUTES>
budget_tokens: <BUDGET_TOKENS>
escalation: <CONTACT>
