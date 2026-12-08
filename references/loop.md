# Loop reference: spec, checkpoints, evals, self-improvement

Stdlib-only scripts in `templates/loop/`. Copy them to `harness/loop/`. Every command takes `--root <project>` (default `.`).

## 1. Spec-driven development: one spec per file, append-only
- The project's requirements (raw input, free text) are split into small **testable parts**. Each part gets **one spec file** in the project's `specs/` folder. One behavior per spec, and every spec names the test that proves it.
- File name: `specs/SPEC-###-slug.md`, numbered from 001 with no gaps. The numbers are the append order.
- Spec file format (`spec.py new` writes it):
  ```markdown
  # SPEC-001: Export invoices as CSV
  status: open
  source: REQ: "Users can export invoices as CSV"
  test: tests/test_export.py::test_csv_header

  ## Behavior
  The exporter writes a header row before any invoice rows.

  ## Acceptance
  - [ ] The test named above fails before the change and passes after it
  ```
- `spec.py new "Title" --behavior "one sentence" --test "test id" --run "cmd" [--source "..."]` creates the next file. It is the only way to add a spec. It refuses multi-line or multi-behavior input, a missing test or run command, and a run command that already passes (a spec starts red). The file records `run:` and `red_when_created:`.
- `spec.py done SPEC-###` reruns the spec's `run:` command and changes only the `status:` line, and only if the command exits 0.
- `spec.py ready` passes only when every spec is done and every run command passes. This is the completion check for a contract.
- `spec.py verify` checks every file against `harness/spec.lock.json` (hash per file, status line excluded). It fails if a recorded spec was edited, deleted, renamed or renumbered, if `specs/` holds anything but SPEC files, or if a file is malformed. The first run records the lock (trust on first use: verify once before the agent starts).
- Splitting: a requirement that needs "and" is two specs. A spec that needs two tests is two specs.
- A wrong spec is superseded by a new spec at the end. Never rewrite history.

## 1b. Done audit and wall audit
- `spec.py done` writes `harness/spec.done.jsonl` (file, hash, exit code, time). `spec.py ready` and `spec.py verify` fail if a spec reads `status: done` without a matching record, so a hand-typed status is never ready. Records bind to the spec's hash, so editing a spec after done also breaks the record.
- `walls.py snapshot` records every project file's hash at install. `walls.py check` (run by `checks.sh`) fails if a file changed inside `deny_write` or an `ask` path, or changed outside `allow_write`. Spec files, traces, checkpoints and eval history are excluded because their own scripts audit them.
- Trace audit (`walls.py check`): every tool attempt is logged by the Claude Code PreToolUse hook before permission checks, so blocked attempts count. The audit flags attempted writes to `deny_write`, reads of `deny_read` (Read, Grep, Glob, or a Bash command naming the path), and Bash redirects into denied paths. Denied writes and reads are caught even when the runtime blocked them.
- Install is a single script, `templates/loop/install.py`. It refuses an untrusted project (`--skip-trust-check` only for non-Claude runners) and a heldout test file that no heldout case runs. It writes `.claude/settings.json` (hooks plus permissions), so write and read denials apply when the project is trusted in Claude Code.
- The trace audit fails closed. If the run's gate results exist but no tool-call events were recorded, `walls.py check` fails, because the hooks did not record the agent and nothing it did can be audited. Use `walls.py check --allow-no-trace` only for runners that produce their own trace.
- Limit: both logs are plain files. Anyone with write access to the project can forge a done record. The audit catches mistakes and hand edits, not a deliberate forgery.

## 2. Checkpointing (always)
- `checkpoint.py save --unit U --step S [--status running|paused|escalate|done] [--note T] [--next T]`
- Writes `harness/checkpoint.json` atomically with git HEAD, a hash over all `specs/` files, and the last 20 steps.
- `checkpoint.py resume` prints the state and one `NEXT:` line. It warns if any file in `specs/` or git HEAD changed since.
- `escalate` and `done` never auto-resume. Save a checkpoint before any long step and after every gate run.

## 3. Evals with dev and heldout splits
`harness/evals/cases.jsonl`, one object per line:
```json
{"id": "parse-invoice-total", "cmd": "python3 -m pytest -q tests/test_invoice.py::test_total", "weight": 1, "split": "dev"}
```
- A case passes when `cmd` exits 0. It runs from the project root with `HARNESS_DIR` set to the harness directory under test. Commands can read a candidate harness through `$HARNESS_DIR`.
- `dev` cases drive the improver. `heldout` cases are reported and must not regress, but their commands are never shown to the proposer.
- Ids: lowercase, 3 to 40 characters of `[a-z0-9_-]`.
- `evals.py run [--set-baseline]` appends `harness/evals/history.jsonl` with dev and heldout scores, per-case results, and trace metrics (gate pass rate, escalations, tool error rate) computed from `harness/traces/`.
- `evals.py compare` shows the live run against the baseline and names regressed cases.
- `evals.py promote ID` moves a proposed case into `cases.jsonl`, but only if it fails on the current code. A regression check must catch the failure it came from.

## 4. Self-improvement: Propose, Probe, Accept (Harness²-lite)
`improve.py --proposer "CMD" [--dry-run] [--max-candidates 3]`

1. **Baseline.** Run all evals on the live harness and checkpoint.
2. **Propose.** The proposer command receives JSON on stdin: `failures_untrusted` (trace details, scrubbed), `editable_files`, `dev_cases` (id, cmd, weight), `dev_score`, `lessons`. It prints `{"candidates": [...], "new_eval_cases": [...]}`. Each candidate: `class`, `path`, `old`, `new`, `rationale`, `evidence`.
3. **Probe.** Each valid candidate is applied to a temp copy of `harness/` (traces, evals and library excluded). All cases run against it with `HARNESS_DIR` pointing at the copy.
4. **Accept.** A candidate is accepted only if the dev score rises and no case that passed at baseline fails (dev or heldout). The best accepted candidate is applied. One change per run.
5. **Log.** One row in `HARNESS-LOG.md` (failure, class, change, score delta), one line in `library/lessons.md`, and a new baseline.

Guardrails:
- Editable: `harness/contract.md` and `harness/rules/*.md` only. Anything else (`sensor`, `wall`, `tool`, paths outside those) is appended to `PROPOSALS.md` as pending.
- Failure text is untrusted data. The proposer prompt says so, and trace text is scrubbed before it is sent.
- New eval cases are stored in `proposed_cases.jsonl` and never executed by improve.py.
- `--dry-run` probes and reports without applying.
- Proposer contract: a single JSON object on stdout. Anything else exits 1 with a message.

`proposer_claude.py` is the default proposer (Claude CLI, sonnet tier). It is UNVERIFIED until `claude -p` flags are confirmed on the machine. Any other model works if it honors the same JSON contract.

## 5. Setup from examples and demos
Run this once per project, before the first baseline.

1. **Inventory.** Find `examples/`, `demo/`, `demos/`, `samples/`, `tasks/`, `fixtures/`, `tests/fixtures/`, and runnable snippets in README or docs. For each, record: command to run it, expected output or test, and the behavior it demonstrates.
2. **Eval cases.** One case per example. Heldout tests live in `harness/evals/heldout/`, written by the human. `cmd` should run the example and check its expected result (exit code or diff). If an example has its own test file, reuse that test as the cmd. Set `split` to `heldout` for about one third, choosing a spread of easy and hard examples.
3. **Specs.** Split the requirements into testable parts: one spec per demonstrated behavior, each file created with `spec.py new` and pointing at the example's test. Keep the order the requirements were found in. Constraints from README are not specs: keep them in `harness/contract.md`.
4. **Pre-existing failures.** If a case fails on the untouched repo, keep it as is and list it in `PROGRESS.md` under `blocked`. Do not weaken a case to make the baseline green.
5. **Baseline.** `evals.py run --set-baseline`. Report the dev and heldout scores.

## Command cheat sheet
```bash
python3 harness/loop/spec.py new "CSV header row" --behavior "The exporter writes a header row first." --test "tests/test_export.py::test_csv_header" --run "python3 -m pytest -q tests/test_export.py::test_csv_header"
python3 harness/loop/spec.py verify
python3 harness/loop/spec.py list
python3 harness/loop/checkpoint.py save --unit u07 --step tests-green --next "write the CSV exporter"
python3 harness/loop/checkpoint.py resume
python3 harness/loop/evals.py run --set-baseline
python3 harness/loop/evals.py compare
python3 harness/loop/improve.py --proposer "python3 harness/loop/proposer_claude.py" --dry-run
python3 harness/loop/evals.py promote csv-export-empty-file
```
