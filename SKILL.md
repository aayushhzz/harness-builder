---
name: harness-builder
description: Build a self-improving, spec-driven agent harness with checkpoints and evals for any project. Triggers - build agent harness, make agent reliable, self-improving agent, spec-driven agent, harness for project, add contract and checks to agent, stop agent saying done when not done, agent checkpoint resume, agent evals.
---

## Intake
- Ask the user only for:
  1. Project path.
  2. Task.
  3. Runner: Claude Code | Agent SDK | Managed Agents | other (follow the shared contract in `references/runners.md`).
  4. Risk: read-only | branch writes | prod.
     - For `read-only` tasks, only `.claude/settings.json` (read-only permissions) and `harness/checks.sh` are needed; use the full harness below for `branch writes` and `prod`.
- Infer everything else from the repo (default `<CONTACT>` to the user if none is found; ask for Managed Agents `<model id>` only when using Managed Agents).
- Read package.json, Makefile, pyproject.toml, Cargo.toml, go.mod, CI config.
- Detect test, typecheck, lint, build commands.
- Detect protected paths: migrations, infra, secrets, lockfiles, CI config.
- Find examples and demos (`examples/`, `demo*/`, `samples/`, `tasks/`, `fixtures/`, `tests/fixtures/`, runnable snippets in README). Each one becomes an eval case, and one requirement in the spec if it shows intended behavior. Procedure: `references/loop.md` "Setup from examples and demos".
- Keep a heldout split. Mark a few representative examples `"split": "heldout"`. The self-improver never sees their commands.

## Triage
- Skip if no failure history exists.
- Classify each failure from transcripts, logs, git history, bug reports.

| Symptom | Class | Fix file |
|---|---|---|
| Wrong task, scope creep | contract | harness/contract.md |
| Breaks project rules | map | AGENTS.md |
| Wrong or misread tool | tool | tool definitions |
| Forgets decisions | state | harness/PROGRESS.md |
| Says done when not | sensor | harness/checks.sh |
| Retries same fix | exit | contract budget and retry cap |
| Touches forbidden files | wall | harness/PROPOSALS.md (human applies to harness/walls.json) |
| Right tools, right info, still fails for a human too | model | no harness change |

- Triage test, in order, per failure:
  1. Could it see the info?
  2. Could it do the action?
  3. Could it tell it was wrong?
- Any "no" = harness bug. Fix the harness, not the prompt.

## Build
Do one step at a time. Verify each before the next. Fill every setup `<PLACEHOLDER>` across all created files before the first run (note: `unit <id>: <summary>` is a runtime commit template; verify no setup placeholders remain before Step 9). Checkpoint after every numbered step (see Checkpointing below).

0. Spec first (always, unless the risk is `read-only`). First copy `templates/loop/*.py` to `harness/loop/` so spec.py exists.
   - Collect the project's requirements into one raw list (from the user, README, issues, docs). Keep it out of `specs/`; `specs/` holds only spec files.
   - Split each requirement into small testable parts. A part is one behavior with one test. A requirement with "and" becomes two parts.
   - Write the test for the behavior first. Then create the spec: `python3 harness/loop/spec.py new "<title>" --behavior "<one sentence>" --test "<test id>" --run "<shell cmd that runs only that test>" --source "<requirement>"`. The command must FAIL now; `new` refuses a spec that already passes. This writes `specs/SPEC-###-<slug>.md`, numbered last.
   - Implement until the test passes, then `python3 harness/loop/spec.py done SPEC-###`. It reruns the command and refuses unless it exits 0.
   - Never edit or delete a recorded spec. Correct a mistake with a new spec that supersedes it.
   - Run `python3 harness/loop/spec.py verify`. The first verify records `harness/spec.lock.json`. Done is `spec.py ready` exiting 0 plus `checks.sh` green.
   - Every spec the contract covers is listed in the contract's done_when.
1. Write harness/contract.md from templates/contract.md.
   - Each task-specific done_when item names a test that fails before and passes after.
2. If AGENTS.md exists, strip line 1 (`# AGENTS.md`) from templates/AGENTS.md and append the `## Harness` section (never overwrite it). If it does not exist, create it from templates/AGENTS.md.
   - Link detailed docs next to the code they govern.
   - Keep AGENTS.md under 60 lines (if appending exceeds 60 lines, move detailed existing rules into linked docs).
   - Confirm Stop rules contain every rule under "Write these rules into AGENTS.md".
3. Define tools.
   - One job per tool.
   - Cap output size.
   - Exit nonzero with a message on failure.
   - Write the tool list into the contract.
4. Write harness/PROGRESS.md from templates/PROGRESS.md.
5. Write harness/checks.sh from templates/checks.sh.
   - Fill TEST_CMD, TYPECHECK_CMD, LINT_CMD, BUILD_CMD from detected commands.
   - Run it on the untouched repo. It must run green.
   - If red, stop and ask the user.
6. Write harness/walls.json from templates/walls.json.
   - Fill every key in walls.json.
   - Do not install by hand. Once contract, AGENTS.md, checks.sh, walls.json, specs and cases are written and filled, run `python3 <skill>/templates/loop/install.py --root .` (Step 8). It refuses unfilled placeholders, empty TEST_CMD, and a second install.
   - Consistency check before the dry run: every `never` glob in contract.md must appear in walls `deny_write`, and every `scope` glob must appear in `allow_write`. Only harness/PROGRESS.md is written under harness/ by the builder. Heldout eval cases (`harness/evals/**`) must stay in `deny_read`. Fix the contract or walls until they agree; the contract wins.
   - Copy and run the runner scripts from `templates/hooks/` (Claude Code) or `templates/sdk/` (Agent SDK) per `references/runners.md`.
   - Add `harness/traces/` and `harness/status.json` to `.gitignore`, and log any unconfirmed runner fields in `harness/README-unverified.md`.
7. Set retry cap 2 and a time/token budget (default `30` minutes, `100000` tokens) in both `harness/contract.md` and `AGENTS.md`.
8. Run `install.py` (see Install below). It copies the tooling and hooks, writes `.claude/settings.json` (hooks plus permissions generated from walls.json, which block writes and reads at run time), records the spec lock, runs the baseline evals, and takes the wall snapshot last. Log any unconfirmed hook/SDK fields in `harness/README-unverified.md`, and confirm every `UNVERIFIED` item before Step 9.
9. Dry run the agent on one trivial unit.
   - Confirm a trace file appears in harness/traces/.
   - Confirm checks.sh ran.
   - Append a fake failure event to a new trace in harness/traces/. Start a run. Confirm the agent follows IMPROVE.md, adds one HARNESS-LOG.md row and leaves checks.sh green. Delete the fake trace, revert any drill harness edit/regression check, remove any drill rows in `HARNESS-LOG.md`/`PROPOSALS.md`, reset `harness/PROGRESS.md` and `harness/status.json`, and revert the trivial unit's code/commit afterwards.

## Self-improvement setup
Self-improvement follows Harness²-lite (propose, probe, accept), label-free and one change per run. Details: `references/loop.md`.
- harness/traces/
  - One file per run: `<run_id>.jsonl`.
  - One event per line. Match templates/trace-event.schema.json.
- harness/HARNESS-LOG.md
  - One row per harness change. Start from templates/HARNESS-LOG.md.
- harness/IMPROVE.md
  - Copy templates/IMPROVE.md verbatim.
- harness/PROPOSALS.md
  - Start from templates/PROPOSALS.md. Log every proposed walls.json change here.
- harness/loop/ (spec, checkpoint, evals, improve, loopio, proposer_claude)
  - Installed by install.py from templates/loop/ and templates/hooks/. Stdlib only. Traces come from the Claude Code PreToolUse and PostToolUseFailure hooks (trace.py). PreToolUse logs every attempt before permission checks, so blocked attempts are recorded too.
- specs/ (project root) and harness/spec.lock.json
  - One file per testable spec, `SPEC-###-<slug>.md`, created only by `spec.py new`. The lock is written by `spec.py verify`.
- harness/evals/cases.jsonl (dev and heldout cases), harness/evals/baseline.json, harness/evals/history.jsonl, harness/evals/proposed_cases.jsonl
  - Build cases from the examples and demos (references/loop.md). Then `python3 harness/loop/evals.py run --set-baseline`.
  - The baseline must be green on the cases the project already passes. Cases that fail on the untouched repo are real findings: list them in PROGRESS.md before the first run.
- harness/rules/ and harness/library/lessons.md
  - Linked docs the improver may edit (`harness/rules/*.md`), and its evidence log (created by improve.py).
- Checkpointing (always)
  - `harness/checkpoint.json` via `python3 harness/loop/checkpoint.py save --unit <id> --step <name> --next "<action>"`.
  - Every run starts with `python3 harness/loop/checkpoint.py resume` and continues from its NEXT line. An escalated checkpoint is never resumed automatically.
  - Add `harness/checkpoint.json`, `harness/evals/history.jsonl`, `harness/traces/` and `harness/status.json` to `.gitignore`.
- Improvement step (after the dry run in Step 9, and whenever evals regress)
  - `python3 harness/loop/improve.py --proposer "python3 harness/loop/proposer_claude.py" --dry-run`, then without `--dry-run`.
  - It only edits harness/contract.md and harness/rules/*.md, and only when the dev score rises with no regression on dev or heldout.
  - Sensor, wall and tool classes go to PROPOSALS.md for a human. New eval cases are proposals: `evals.py promote <id>` keeps one only if it fails now.
- Runner hooks. Follow references/runners.md.
  - Hook 1: append a trace event on every tool call.
  - Hook 2: on stop, run harness/checks.sh and write `gate_result` (plus `failure`/`escalate` on fail/cap).
  - Hook 2 also runs `spec.py verify` through checks.sh once harness/loop/ exists.

## Install
Prerequisite: open the project once in Claude Code interactively and accept the workspace trust dialog. Without it Claude Code ignores `.claude/settings.json`, so the write and read denials do not apply. Do not change the trust setting for the user. install.py checks this read-only in `~/.claude.json` and refuses an untrusted project. Use `--skip-trust-check` only for runners other than Claude Code.
`python3 <skill>/templates/loop/install.py --root <project>` is the only install path. In order it:
1. Refuses if the project is not trusted, if contract.md, AGENTS.md, checks.sh or walls.json has an unfilled placeholder or walls entry, an empty TEST_CMD, no specs, a heldout test file that no heldout case in cases.jsonl runs, or if the project is already installed (`--force` only on purpose).
2. Copies tooling (harness/loop, harness/hooks), and the harness docs only when missing.
3. Writes `.claude/settings.json`: the hook config plus permissions from walls.json via gen_permissions.py. Write and read denials take effect at run time.
4. Runs `spec.py verify` (records the spec lock, so later hand edits to specs are caught) and the baseline evals.
5. Saves the install checkpoint, then takes the wall snapshot last.

After install, `checks.sh` audits the run: file changes outside allow_write, denied writes and reads attempted in the trace (even blocked ones), Bash redirects into denied paths, and spec done records.

## Write these rules into AGENTS.md
- Do not edit harness/walls.json. Propose changes in harness/PROPOSALS.md.
- Do not edit a gate to pass it.
- Stop at the retry cap or budget. Escalate.
- Irreversible actions require human approval: deploy, delete, migrate, send, publish, force-push.
- Commit after each completed unit. Message: `unit <id>: <summary>`.
- Record every decision, dead end, and blocker in harness/PROGRESS.md.
- Specs are one file per testable part in `specs/`. Add with `spec.py new`, never edit, rename or delete a recorded spec.
- Checkpoint at every step and gate run; resume from `checkpoint.py resume` first.
- Measure, don't assert: run `evals.py run` after each finished unit. A change that lowers the dev score or regresses any case is reverted.

## Report to user
Send one message containing:
- Files created.
- checks.sh result (including the spec gate).
- Specs: list of `specs/SPEC-###` files with their tests, and `spec.py verify` result.
- Eval baseline: dev and heldout scores, and any cases that fail on the untouched repo.
- Dry-run result.
- Checkpoint state (`checkpoint.py resume` output).
- Unresolved UNVERIFIED items (if any).
- Open questions.

## Setup from examples and demos
This is how the skill derives specs and evals from a repo's own examples. Follow `references/loop.md` for the exact format. In short:
1. List every example, demo, sample, fixture and task folder. For each, note its command (from README, Makefile, package scripts, or its own test file) and the behavior it shows.
2. One eval case per example: `cmd` runs the example and checks its expected output or test. Use `split: "heldout"` for roughly a third of them. Heldout tests must be written by the human into `harness/evals/heldout/` (the builder's walls deny reading that folder). Never point a heldout case at an example file the builder can read.
3. One spec file per behavior an example demonstrates, created with `spec.py new`, pointing at that example's test.
4. If an example already fails on the untouched repo, record it in PROGRESS.md as a finding. Do not weaken its case.
5. Run `evals.py run --set-baseline` and report the scores in the final message.
