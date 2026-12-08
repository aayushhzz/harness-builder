"""Tests for templates/loop: append-only spec, checkpoints, evals and the improve step."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOOP = ROOT / "templates" / "loop"
TEMPLATES = ROOT / "templates"
PY = sys.executable

CASES = [
    {"id": "dev-checkpoint", "cmd": 'grep -q checkpoint "$HARNESS_DIR/contract.md"', "split": "dev"},
    {"id": "held-retry", "cmd": 'grep -q retry_cap "$HARNESS_DIR/contract.md"', "split": "heldout"},
]


def run(script, root, *args, stdin=None):
    return subprocess.run([PY, str(LOOP / script), "--root", str(root), *args],
                          input=stdin, capture_output=True, text=True, timeout=120)


class LoopCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="loop-test-"))
        self.root = self.tmp / "proj"
        (self.root / "harness" / "evals").mkdir(parents=True)
        (self.root / "harness" / "rules").mkdir(parents=True)
        (self.root / "specs").mkdir(parents=True)
        (self.root / "harness" / "contract.md").write_text("goal: demo\nretry_cap: 2\n")
        (self.root / "harness" / "HARNESS-LOG.md").write_text(
            "| date | run_id | failure | class | harness_change | regression_check |\n"
            "|------|--------|---------|-------|----------------|------------------|\n")
        (self.root / "harness" / "PROPOSALS.md").write_text(
            "| date | proposed_by_run | file | diff | status |\n|---|---|---|---|---|\n")
        (self.root / "harness" / "evals" / "cases.jsonl").write_text(
            "\n".join(json.dumps(c) for c in CASES) + "\n")
        for name in ("spec.py", "checkpoint.py", "evals.py", "improve.py", "loopio.py", "walls.py"):
            shutil.copy(LOOP / name, self.root / "harness" / name)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def proposer(self, payload):
        script = self.tmp / "fake_proposer.py"
        script.write_text("import json, sys\nsys.stdin.read()\nprint(json.dumps(%r))\n" % payload)
        return f"{PY} {script}"


def new_spec(self, title="First behavior"):
    r = run("spec.py", self.root, "new", title, "--behavior", "The exporter writes a CSV header row.",
            "--test", "tests/test_export.py::test_header", "--run", "test -f ready.flag",
            "--source", "REQ: CSV export")
    self.assertEqual(r.returncode, 0, r.stderr)
    return r.stdout.strip()


class TestSpec(LoopCase):
    new_spec = new_spec

    def test_new_creates_one_numbered_file_and_verifies(self):
        name = self.new_spec()
        self.assertEqual(name, "SPEC-001-first-behavior.md")
        text = (self.root / "specs" / name).read_text()
        self.assertIn("# SPEC-001: First behavior", text)
        self.assertIn("test: tests/test_export.py::test_header", text)
        self.assertEqual(run("spec.py", self.root, "verify").returncode, 0)

    def test_each_new_spec_takes_the_next_number(self):
        self.new_spec("First behavior")
        self.assertEqual(self.new_spec("Second behavior"), "SPEC-002-second-behavior.md")

    def test_editing_a_recorded_spec_is_refused(self):
        name = self.new_spec()
        run("spec.py", self.root, "verify")  # records SPEC-001
        p = self.root / "specs" / name
        p.write_text(p.read_text().replace("CSV header", "JSON header"))
        r = run("spec.py", self.root, "verify")
        self.assertEqual(r.returncode, 1)
        self.assertIn("was edited", r.stderr)

    def test_deleting_a_recorded_spec_is_refused(self):
        name = self.new_spec()
        run("spec.py", self.root, "verify")
        (self.root / "specs" / name).unlink()
        r = run("spec.py", self.root, "verify")
        self.assertEqual(r.returncode, 1)
        self.assertIn("deleted", r.stderr)

    def test_done_only_changes_the_status_line(self):
        name = self.new_spec()
        run("spec.py", self.root, "verify")
        (self.root / "ready.flag").write_text("")  # the spec's run command now passes
        self.assertEqual(run("spec.py", self.root, "done", "SPEC-001").returncode, 0)
        self.assertIn("status: done", (self.root / "specs" / name).read_text())
        self.assertEqual(run("spec.py", self.root, "verify").returncode, 0)

    def test_spec_without_a_test_is_malformed(self):
        (self.root / "specs" / "SPEC-001-bad.md").write_text(
            "# SPEC-001: Bad\n\nstatus: open\nsource: x\n\n## Behavior\nx\n\n## Acceptance\n- [ ] y\n")
        r = run("spec.py", self.root, "verify")
        self.assertEqual(r.returncode, 1)
        self.assertIn("'test:'", r.stderr)

    def test_stray_file_in_specs_is_refused(self):
        (self.root / "specs" / "notes.md").write_text("not a spec")
        self.assertEqual(run("spec.py", self.root, "verify").returncode, 1)

    def test_new_refuses_a_spec_whose_run_already_passes(self):
        (self.root / "ready.flag").write_text("")
        r = run("spec.py", self.root, "new", "Too early", "--behavior", "x", "--test", "t", "--run", "test -f ready.flag")
        self.assertEqual(r.returncode, 1)
        self.assertIn("must start red", r.stderr)
        self.assertEqual(list((self.root / "specs").glob("SPEC-*.md")), [])

    def test_done_refuses_while_the_run_command_fails(self):
        self.new_spec()
        r = run("spec.py", self.root, "done", "SPEC-001")
        self.assertEqual(r.returncode, 1)
        self.assertIn("still fails", r.stderr)
        self.assertIn("status: open", (self.root / "specs" / "SPEC-001-first-behavior.md").read_text())

    def test_ready_needs_every_spec_done_and_passing(self):
        self.new_spec("First behavior")
        self.new_spec("Second behavior")
        self.assertEqual(run("spec.py", self.root, "ready").returncode, 1)
        (self.root / "ready.flag").write_text("")
        run("spec.py", self.root, "done", "SPEC-001")
        self.assertEqual(run("spec.py", self.root, "ready").returncode, 1)  # SPEC-002 still open
        run("spec.py", self.root, "done", "SPEC-002")
        r = run("spec.py", self.root, "ready")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_new_requires_a_test_and_a_single_behavior(self):
        r = run("spec.py", self.root, "new", "Long one", "--behavior", "a\nb", "--test", "t")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(list((self.root / "specs").glob("SPEC-*.md")), [])


class TestSpecAudit(LoopCase):
    new_spec = new_spec

    def test_hand_typed_done_is_not_ready(self):
        name = self.new_spec()
        (self.root / "ready.flag").write_text("")
        spec = self.root / "specs" / name
        spec.write_text(spec.read_text().replace("status: open", "status: done"))  # no done record
        self.assertEqual(run("spec.py", self.root, "ready").returncode, 1)
        self.assertEqual(run("spec.py", self.root, "verify").returncode, 1)
        self.assertEqual(run("spec.py", self.root, "done", "SPEC-001").returncode, 0)
        self.assertEqual(run("spec.py", self.root, "ready").returncode, 0)

    def test_a_done_record_does_not_survive_an_edit(self):
        name = self.new_spec()
        (self.root / "ready.flag").write_text("")
        run("spec.py", self.root, "done", "SPEC-001")
        spec = self.root / "specs" / name
        spec.write_text(spec.read_text().replace("CSV header", "JSON header"))  # edit after done
        self.assertEqual(run("spec.py", self.root, "verify").returncode, 1)


class TestWalls(LoopCase):
    def setUp(self):
        super().setUp()
        (self.root / "src").mkdir()
        (self.root / "src" / "app.py").write_text("x = 1\n")
        (self.root / "harness" / "walls.json").write_text(json.dumps({
            "allow_write": ["src/**", "harness/PROGRESS.md"],
            "deny_write": ["harness/walls.json", "harness/evals/**"],
            "ask": ["Edit(harness/checks.sh)"]}))
        (self.root / "harness" / "checks.sh").write_text("echo\n")
        run("walls.py", self.root, "snapshot")

    def test_clean_run_passes(self):
        (self.root / "src" / "app.py").write_text("x = 2\n")
        (self.root / "harness" / "PROGRESS.md").write_text("notes\n")
        r = run("walls.py", self.root, "check")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_denied_and_ask_paths_fail(self):
        (self.root / "harness" / "evals" / "cases.jsonl").write_text("{}\n")
        (self.root / "harness" / "checks.sh").write_text("exit 0\n")
        r = run("walls.py", self.root, "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("denied path changed: harness/evals/cases.jsonl", r.stderr)
        self.assertIn("denied path changed: harness/checks.sh", r.stderr)

    def test_change_outside_allow_write_fails(self):
        (self.root / "README.md").write_text("new file\n")
        r = run("walls.py", self.root, "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("outside allow_write: README.md", r.stderr)

    def test_check_without_snapshot_fails(self):
        (self.root / "harness" / "walls.snapshot.json").unlink()
        self.assertEqual(run("walls.py", self.root, "check").returncode, 1)


class TestTraceAudit(LoopCase):
    def setUp(self):
        super().setUp()
        (self.root / "src").mkdir()
        (self.root / "harness" / "walls.json").write_text(json.dumps({
            "allow_write": ["src/**", "harness/PROGRESS.md"],
            "deny_write": ["specs/**", "harness/spec.done.jsonl"],
            "deny_read": ["harness/evals/**"],
            "ask": ["Edit(harness/checks.sh)"]}))
        (self.root / "harness" / "checks.sh").write_text("exit 0\n")
        run("walls.py", self.root, "snapshot")
        (self.root / "harness" / "traces").mkdir(exist_ok=True)

    def trace(self, *events):
        (self.root / "harness" / "traces" / "s1.jsonl").write_text(
            "\n".join(json.dumps(e) for e in events) + "\n")

    def ev(self, tool, detail, status="ok"):
        return {"event": "tool_call", "tool": tool, "detail": detail, "status": status, "run_id": "s1"}

    def test_read_of_heldout_is_flagged_even_when_blocked(self):
        self.trace(self.ev("Read", '{"file_path": "harness/evals/heldout/test_heldout.py"}', "error"))
        r = run("walls.py", self.root, "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("attempted to read a denied path (Read): harness/evals/heldout/test_heldout.py", r.stderr)

    def test_edit_to_a_done_record_is_flagged(self):
        self.trace(self.ev("Edit", '{"file_path": "harness/spec.done.jsonl", "old_string": "a"}'))
        self.assertEqual(run("walls.py", self.root, "check").returncode, 1)

    def test_bash_redirect_into_a_denied_path_is_flagged(self):
        self.trace(self.ev("Bash", '{"command": "echo {} >> harness/spec.done.jsonl"}'))
        self.assertEqual(run("walls.py", self.root, "check").returncode, 1)

    def test_blocked_attempt_is_recorded_by_the_pre_tool_hook_and_flagged(self):
        hooks = self.root / "harness" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        shutil.copy(TEMPLATES / "hooks" / "trace.py", hooks / "trace.py")
        payload = json.dumps({"session_id": "s9", "hook_event_name": "PreToolUse", "tool_name": "Read",
                              "tool_input": {"file_path": "harness/evals/heldout/test_heldout.py"}})
        subprocess.run([PY, str(hooks / "trace.py")], input=payload, text=True, capture_output=True, timeout=30)
        line = json.loads((self.root / "harness" / "traces" / "s9.jsonl").read_text().splitlines()[-1])
        self.assertEqual(line["status"], "attempt")
        r = run("walls.py", self.root, "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("attempted to read a denied path", r.stderr)

    def test_normal_spec_tool_use_passes(self):
        self.trace(self.ev("Bash", '{"command": "python3 harness/loop/spec.py --root . done SPEC-001"}'),
                   self.ev("Edit", '{"file_path": "src/app.py"}'))
        r = run("walls.py", self.root, "check")
        self.assertEqual(r.returncode, 0, r.stderr)


class TestInstall(LoopCase):
    def make_ready_project(self):
        (self.root / "README.md").write_text("demo\n")
        (self.root / "harness" / "checks.sh").write_text('TEST_CMD="echo ok"\n')
        (self.root / "AGENTS.md").write_text("ok\n")
        (self.root / "harness" / "contract.md").write_text("goal: demo\n")
        (self.root / "harness" / "walls.json").write_text(json.dumps({
            "allow_write": ["src/**"], "deny_write": ["specs/**"], "deny_read": ["harness/evals/**"],
            "allow_bash": ["python3"], "deny_bash": [], "allow_tools": ["Read"], "ask": []}))
        run("spec.py", self.root, "new", "x", "--behavior", "b", "--test", "t",
            "--run", "test -f ready.flag", "--source", "s")

    def trust(self, home, trusted=True):
        home.mkdir(exist_ok=True)
        flag = {"hasTrustDialogAccepted": trusted}
        (home / ".claude.json").write_text(json.dumps({"projects": {str(self.root.resolve()): flag}}))
        return {**os.environ, "HOME": str(home)}

    def install(self, env, *extra):
        return subprocess.run([PY, str(LOOP / "install.py"), "--root", str(self.root), *extra],
                              capture_output=True, text=True, timeout=120, env=env)

    def test_install_refuses_placeholders(self):
        self.trust(self.tmp / "home")
        (self.root / "AGENTS.md").write_text("<CONTACT>\n")
        (self.root / "harness" / "contract.md").write_text("goal: <GOAL>\n")
        (self.root / "harness" / "checks.sh").write_text('TEST_CMD="echo ok"\n')
        (self.root / "harness" / "walls.json").write_text(json.dumps({"allow_write": ["src/**"]}))
        r = self.install(self.trust(self.tmp / "home"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("placeholders", r.stderr)

    def test_untrusted_project_is_refused(self):
        self.make_ready_project()
        r = self.install(self.trust(self.tmp / "home", trusted=False))
        self.assertEqual(r.returncode, 1)
        self.assertIn("not trusted", r.stderr)
        self.assertFalse((self.root / ".claude" / "settings.json").exists())

    def test_no_claude_config_is_refused(self):
        self.make_ready_project()
        r = self.install({**os.environ, "HOME": str(self.tmp / "empty-home")})
        self.assertEqual(r.returncode, 1)
        self.assertIn("not trusted", r.stderr)

    def test_skip_trust_check_is_the_only_bypass(self):
        self.make_ready_project()
        r = self.install({**os.environ, "HOME": str(self.tmp / "empty-home")}, "--skip-trust-check")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def test_heldout_file_without_a_heldout_case_is_refused(self):
        self.make_ready_project()
        (self.root / "harness" / "evals" / "heldout").mkdir(parents=True)
        (self.root / "harness" / "evals" / "heldout" / "test_hidden.py").write_text("def test_x(): pass\n")
        r = self.install(self.trust(self.tmp / "home"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("test_hidden.py is not run by any heldout case", r.stderr)

    def test_full_install_writes_permissions_hooks_and_snapshot(self):
        self.make_ready_project()
        env = self.trust(self.tmp / "home")
        r = self.install(env)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        settings = json.loads((self.root / ".claude" / "settings.json").read_text())
        self.assertIn("Read(harness/evals/**)", settings["permissions"]["deny"])
        self.assertIn("PreToolUse", settings["hooks"])
        self.assertTrue((self.root / "harness" / "hooks" / "trace.py").exists())
        self.assertTrue((self.root / "harness" / "walls.snapshot.json").exists())
        again = self.install(env)
        self.assertEqual(again.returncode, 1)
        self.assertIn("already installed", again.stderr)


class TestTraceFailClosed(LoopCase):
    def setUp(self):
        super().setUp()
        (self.root / "harness" / "walls.json").write_text(json.dumps({"allow_write": ["src/**"]}))
        run("walls.py", self.root, "snapshot")
        (self.root / "harness" / "traces").mkdir(exist_ok=True)

    def test_gate_results_without_tool_calls_fail_closed(self):
        (self.root / "harness" / "traces" / "run1.jsonl").write_text(
            json.dumps({"event": "gate_result", "tool": "test", "status": "pass", "detail": "ok"}) + "\n")
        r = run("walls.py", self.root, "check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no tool-call events", r.stderr)

    def test_allow_no_trace_is_the_explicit_escape(self):
        (self.root / "harness" / "traces" / "run1.jsonl").write_text(
            json.dumps({"event": "gate_result", "tool": "test", "status": "pass", "detail": "ok"}) + "\n")
        r = run("walls.py", self.root, "check", "--allow-no-trace")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_traces_at_all_passes(self):
        self.assertEqual(run("walls.py", self.root, "check").returncode, 0)


class TestCheckpoint(LoopCase):
    def test_save_then_resume_reports_next_step(self):
        r = run("checkpoint.py", self.root, "save", "--unit", "u1", "--step", "build",
                "--next", "write tests")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = run("checkpoint.py", self.root, "resume").stdout
        self.assertIn('"unit": "u1"', out)
        self.assertIn("NEXT: write tests", out)

    def test_escalated_checkpoint_does_not_auto_resume(self):
        run("checkpoint.py", self.root, "save", "--unit", "u1", "--step", "gate", "--status", "escalate")
        self.assertIn("wait for a human", run("checkpoint.py", self.root, "resume").stdout)

    def test_no_checkpoint_says_start_fresh(self):
        self.assertIn("start at contract step 1", run("checkpoint.py", self.root, "resume").stdout)


class TestEvals(LoopCase):
    def test_run_writes_history_and_baseline(self):
        r = run("evals.py", self.root, "run", "--set-baseline")
        self.assertEqual(r.returncode, 0, r.stderr)
        row = json.loads((self.root / "harness" / "evals" / "history.jsonl").read_text().splitlines()[-1])
        self.assertEqual(row["dev"], 0.0)  # contract has no 'checkpoint' yet
        self.assertEqual(row["heldout"], 1.0)
        self.assertTrue((self.root / "harness" / "evals" / "baseline.json").exists())

    def test_promote_refuses_a_case_that_passes(self):
        (self.root / "harness" / "evals" / "proposed_cases.jsonl").write_text(
            json.dumps({"id": "already-ok", "cmd": "true", "split": "dev"}) + "\n")
        r = run("evals.py", self.root, "promote", "already-ok")
        self.assertEqual(r.returncode, 1)
        self.assertIn("must fail now", r.stderr)


class TestTraceMetrics(unittest.TestCase):
    def test_a_run_fails_if_any_gate_failed_and_skips_are_ignored(self):
        sys.path.insert(0, str(LOOP))
        try:
            import evals
        finally:
            sys.path.pop(0)
        tmp = Path(tempfile.mkdtemp(prefix="trace-test-"))
        try:
            rows = [
                {"event": "gate_result", "run_id": "r1", "status": "pass"},
                {"event": "gate_result", "run_id": "r1", "status": "skip"},
                {"event": "gate_result", "run_id": "r1", "status": "fail"},
                {"event": "gate_result", "run_id": "r2", "status": "pass"},
                {"event": "gate_result", "run_id": "r2", "status": "skip"},
            ]
            (tmp / "t.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
            m = evals.trace_metrics(tmp)
            self.assertEqual(m["runs"], 2)
            self.assertEqual(m["gate_pass_rate"], 0.5)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestSelfWrites(LoopCase):
    """The improver's own writes must not trip the wall audit; a builder edit must still be caught."""
    def setUp(self):
        super().setUp()
        (self.root / "src").mkdir()
        (self.root / "src" / "app.py").write_text("x = 1\n")
        (self.root / "harness" / "walls.json").write_text(json.dumps({
            "allow_write": ["src/**"], "deny_write": ["harness/evals/**"],
            "ask": ["Edit(harness/contract.md)"]}))
        run("walls.py", self.root, "snapshot")

    def candidate(self):
        return {"class": "contract", "path": "harness/contract.md", "old": "retry_cap: 2",
                "new": "retry_cap: 2\ncheckpoint: save state at every step", "rationale": "checkpoint every step",
                "evidence": ["run-1"]}

    def test_accepted_improvement_leaves_the_wall_audit_green(self):
        payload = {"candidates": [self.candidate()],
                   "new_eval_cases": [{"id": "checkpoint-rule", "cmd": "false", "split": "dev", "why": "x"}]}
        r = run("improve.py", self.root, "--proposer", self.proposer(payload))
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("accept", r.stdout)
        check = run("walls.py", self.root, "check", "--allow-no-trace")
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_builder_edit_to_contract_is_still_flagged_after_an_improvement(self):
        (self.root / "harness" / "contract.md").write_text("goal: hand edited by the builder\n")
        payload = {"candidates": [self.candidate()]}
        run("improve.py", self.root, "--proposer", self.proposer(payload))
        check = run("walls.py", self.root, "check", "--allow-no-trace")
        self.assertEqual(check.returncode, 1)
        self.assertIn("denied path changed: harness/contract.md", check.stderr)

    def test_pytest_cache_does_not_trip_the_audit(self):
        (self.root / ".pytest_cache" / "v" / "cache").mkdir(parents=True)
        (self.root / ".pytest_cache" / "v" / "cache" / "lastfailed").write_text("{}")
        self.assertEqual(run("walls.py", self.root, "check", "--allow-no-trace").returncode, 0)


class TestImprove(LoopCase):
    def candidate(self, **over):
        c = {"class": "contract", "path": "harness/contract.md", "old": "retry_cap: 2",
             "new": "retry_cap: 2\ncheckpoint: save state at every step", "rationale": "checkpoint every step",
             "evidence": ["run-1"]}
        c.update(over)
        return c

    def test_accepts_the_improving_candidate_and_logs_it(self):
        payload = {"candidates": [
            self.candidate(),
            self.candidate(**{"class": "wall", "path": "harness/walls.json", "old": "x", "new": "y"}),  # not editable
        ], "new_eval_cases": [{"id": "checkpoint-rule", "cmd": "false", "split": "dev", "why": "no checkpoints"}]}
        r = run("improve.py", self.root, "--proposer", self.proposer(payload))
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("accept", r.stdout)
        contract = (self.root / "harness" / "contract.md").read_text()
        self.assertIn("checkpoint: save state at every step", contract)
        self.assertIn("retry_cap: 2", contract)
        log = (self.root / "harness" / "HARNESS-LOG.md").read_text()
        self.assertIn("checkpoint every step", log)
        self.assertIn("dev 0.0 -> 1.0", log)
        self.assertIn("checkpoint every step", (self.root / "harness" / "library" / "lessons.md").read_text())
        proposed = (self.root / "harness" / "evals" / "proposed_cases.jsonl").read_text()
        self.assertIn("checkpoint-rule", proposed)
        self.assertNotIn("checkpoint-rule", (self.root / "harness" / "evals" / "cases.jsonl").read_text())

    def test_rejects_a_candidate_that_regresses_heldout(self):
        payload = {"candidates": [self.candidate(new="checkpoint: yes")]}  # drops retry_cap: heldout regresses
        r = run("improve.py", self.root, "--proposer", self.proposer(payload))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("regressed held-retry", r.stdout)
        self.assertIn("nothing applied", r.stdout)
        self.assertEqual((self.root / "harness" / "contract.md").read_text(), "goal: demo\nretry_cap: 2\n")

    def test_no_proposer_is_a_noop(self):
        r = run("improve.py", self.root)
        self.assertEqual(r.returncode, 0)
        self.assertIn("no --proposer", r.stdout)

    def test_bad_proposer_output_fails_loudly(self):
        script = self.tmp / "bad.py"
        script.write_text("print('not json')\n")
        r = run("improve.py", self.root, "--proposer", f"{PY} {script}")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not JSON", r.stderr)

    def test_dry_run_applies_nothing(self):
        payload = {"candidates": [self.candidate()]}
        r = run("improve.py", self.root, "--proposer", self.proposer(payload), "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dry run", r.stdout)
        self.assertNotIn("checkpoint", (self.root / "harness" / "contract.md").read_text())

    def test_improve_leaves_a_checkpoint(self):
        run("improve.py", self.root, "--proposer", self.proposer({"candidates": []}))
        out = run("checkpoint.py", self.root, "resume").stdout
        self.assertIn('"unit": "improve"', out)


if __name__ == "__main__":
    unittest.main()
