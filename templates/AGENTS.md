# AGENTS.md

## Harness

### Start here
1. Run `python3 harness/loop/checkpoint.py resume`. If it shows a checkpoint, continue from its NEXT line; if it says escalated, stop and wait for a human.
2. Read `harness/contract.md`, `harness/PROGRESS.md` and the `specs/` files the unit covers. Build only what the specs require.
3. At run start, read `harness/IMPROVE.md` and follow it if any trace in `harness/traces/` has a `failure` or `escalate` event.
4. Work only inside the contract scope.

### Layout
- Architecture: <ARCHITECTURE_DOC> | Rules: <RULES_DOC> | Testing: <TESTING_DOC>
- Specs: `specs/SPEC-###-*.md` (one behavior per file). Harness: `harness/contract.md`, `harness/PROGRESS.md`, `harness/checks.sh`, `harness/walls.json`, `harness/IMPROVE.md`, `harness/traces/`, `harness/HARNESS-LOG.md`, `harness/PROPOSALS.md`
- Loop: `harness/loop/` (spec, checkpoint, evals, improve), `harness/evals/cases.jsonl`, `harness/library/lessons.md`, `harness/rules/*.md`

### Never touch
- <NEVER_TOUCH_PATHS>
- `harness/walls.json`, `harness/hooks/**`, `.claude/settings.json`, `harness/IMPROVE.md`, `harness/traces/**`, `harness/status.json`
- `harness/loop/**`, `specs/**` and `harness/spec.lock.json` (use `spec.py`), `harness/evals/**` (cases and baseline are human-owned)
- `harness/checks.sh` gate lines (add only; never edit or delete)
- `harness/spec.done.jsonl` and `harness/walls.snapshot.json` (written only by their scripts)
- `harness/HARNESS-LOG.md` rows (append only)

### Commands
- Run all gates: `<CHECKS_COMMAND>` (after every finished unit; commit after every green unit)

### Stop rules
- Do not edit `harness/walls.json`. Propose changes in `harness/PROPOSALS.md`.
- Do not edit a gate to pass it.
- Stop at the retry cap (2 per unit) or budget (<BUDGET_MINUTES> minutes or <BUDGET_TOKENS> tokens), or on the same error twice. Write state to `harness/PROGRESS.md`, notify <CONTACT>, and stop (runner hooks emit `escalate`).
- Irreversible actions require human approval: deploy, delete, migrate, send, publish, force-push.
- Commit after each completed unit. Message: `unit <id>: <summary>`.
- Record every decision, dead end, and blocker in `harness/PROGRESS.md`.
- Specs are append-only, one file per testable behavior. Add one with `python3 harness/loop/spec.py new "<title>" --behavior "<one sentence>" --test "<test id>" --run "<shell cmd>"`. The run command must fail when the spec is created. Never edit, rename or delete one. Tick one with `spec.py done SPEC-###`, which runs its command and refuses unless it passes. Run `spec.py verify` before each commit.
- Checkpoint before and after every unit and every gate run: `python3 harness/loop/checkpoint.py save --unit <id> --step <name> --next "<next action>"`. Use `--status escalate` when stopping.
- Measure, don't assert: `python3 harness/loop/evals.py run` after each finished unit. A change that lowers the dev score or regresses a case is reverted.
- Never declare done unless `python3 harness/loop/spec.py --root . ready` exits 0 and `harness/checks.sh` is green. Do not edit `harness/contract.md` to tick anything.
