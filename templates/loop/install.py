#!/usr/bin/env python3
"""Install the harness into a project in one deterministic step. Run it from the skill folder:

  python3 <skill>/templates/loop/install.py --root <project> [--force]

Preconditions, all checked before anything is written:
  - the project is trusted in Claude Code (read-only check of ~/.claude.json), unless --skip-trust-check.
  - every heldout test file is run by a heldout case in harness/evals/cases.jsonl.
  - harness/contract.md, AGENTS.md, harness/checks.sh and harness/walls.json exist and have no placeholders left
    (uppercase <PLACEHOLDER> tokens, unfilled "<..." walls entries, or an empty TEST_CMD).
  - specs/ holds at least one spec file, each with a passing-check-free run command (spec.py enforces this).

Steps, in order:
  1. Copy tooling: harness/loop/ and harness/hooks/ (always overwritten), and the harness docs and
     schema (only when missing, so a filled PROGRESS.md or HARNESS-LOG.md is never clobbered).
  2. Merge the Claude Code hook config into .claude/settings.json and generate its permissions from
     walls.json (harness/hooks/gen_permissions.py). This is what blocks writes and reads at run time.
  3. Record the spec lock (spec.py verify) and the baseline evals when cases exist.
  4. Save the install checkpoint.
  5. Take the wall snapshot LAST, so nothing written during install counts as a builder change.

Refuses to run twice (a second install would reset the snapshot) unless --force is given.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE.parent
PLACEHOLDER = re.compile(r"<[A-Z][A-Z0-9_]*>")
DOCS = ["PROGRESS.md", "HARNESS-LOG.md", "PROPOSALS.md", "IMPROVE.md", "trace-event.schema.json"]
PROJECT_FILES = {"contract.md": "harness/contract.md", "AGENTS.md": "AGENTS.md",
                 "checks.sh": "harness/checks.sh", "walls.json": "harness/walls.json"}


def die(msg):
    print(f"install: {msg}", file=sys.stderr)
    sys.exit(1)


def trust_accepted(root):
    """Read-only check of Claude Code's workspace trust. Without it, .claude/settings.json is ignored."""
    cfg = Path.home() / ".claude.json"
    try:
        data = json.loads(cfg.read_text())
    except (OSError, ValueError):
        return False
    return bool(data.get("projects", {}).get(str(root), {}).get("hasTrustDialogAccepted"))


def check_heldout(root):
    """Every heldout test file must be run by a heldout case, or heldout coverage is an illusion."""
    d = root / "harness/evals/heldout"
    files = sorted(d.rglob("*.py")) if d.exists() else []
    if not files:
        return
    cases = read_cases(root)
    held = [c["cmd"] for c in cases if c.get("split") == "heldout"]
    if not held:
        die("harness/evals/heldout has tests but cases.jsonl has no heldout case that runs them")
    for f in files:
        rel = f.relative_to(root).as_posix()
        covered = any(rel in cmd or ("harness/evals/heldout" in cmd and "discover" in cmd) for cmd in held)
        if not covered:
            die(f"{rel} is not run by any heldout case in harness/evals/cases.jsonl")


def read_cases(root):
    p = root / "harness/evals/cases.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def preflight(root, skip_trust):
    if not skip_trust and not trust_accepted(root):
        die(f"{root} is not trusted in Claude Code. Open it in Claude Code, accept the workspace trust "
            "dialog, then re-run. Without that, .claude/settings.json is ignored and nothing is enforced. "
            "Use --skip-trust-check only for runners other than Claude Code.")
    for label, rel in PROJECT_FILES.items():
        p = root / rel
        if not p.exists():
            die(f"{rel} is missing; write it from templates/{label} and fill it in first")
    for rel in ("harness/contract.md", "AGENTS.md", "harness/checks.sh"):
        text = (root / rel).read_text()
        found = PLACEHOLDER.findall(text)
        if found:
            die(f"{rel} still has placeholders: {', '.join(sorted(set(found)))}")
    walls = json.loads((root / "harness/walls.json").read_text())
    unfilled = [v for k, vs in walls.items() for v in (vs if isinstance(vs, list) else [vs])
                if isinstance(v, str) and v.startswith("<")]
    if unfilled:
        die(f"harness/walls.json has unfilled entries: {unfilled[:3]}")
    m = re.search(r'^TEST_CMD="(.+)"$', (root / "harness/checks.sh").read_text(), re.M)
    if not m:
        die("harness/checks.sh has an empty TEST_CMD; set it to the project's test command")
    specs = list((root / "specs").glob("SPEC-*.md")) if (root / "specs").exists() else []
    if not specs:
        die("specs/ has no SPEC-*.md files; create specs with harness/loop/spec.py new first")
    check_heldout(root)


def copy_tooling(root, force):
    for d in ("loop", "hooks"):
        (root / "harness" / d).mkdir(parents=True, exist_ok=True)
    for f in (TEMPLATES / "loop").glob("*.py"):
        shutil.copy2(f, root / "harness/loop" / f.name)
    for name in ("trace.py", "gate.py", "gen_permissions.py"):
        shutil.copy2(TEMPLATES / "hooks" / name, root / "harness/hooks" / name)
    for name in DOCS:
        dst = root / "harness" / name
        if force or not dst.exists():
            shutil.copy2(TEMPLATES / name, dst)
    for d in ("evals", "rules", "library", "traces"):
        (root / "harness" / d).mkdir(parents=True, exist_ok=True)


def merge_hooks(root):
    template = json.loads((TEMPLATES / "hooks" / "settings.json").read_text())
    path = root / ".claude" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = json.loads(path.read_text()) if path.exists() else {}
    settings["hooks"] = template["hooks"]
    path.write_text(json.dumps(settings, indent=2) + "\n")
    r = subprocess.run([sys.executable, str(root / "harness/hooks/gen_permissions.py")],
                       cwd=str(root), capture_output=True, text=True)
    if r.returncode != 0:
        die(f"gen_permissions failed: {r.stderr.strip()}")


def run_loop(root, *args):
    return subprocess.run([sys.executable, str(root / "harness/loop" / args[0]), "--root", str(root), *args[1:]],
                          capture_output=True, text=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".", type=Path)
    ap.add_argument("--force", action="store_true", help="reinstall; resets the wall snapshot (visible in the output)")
    ap.add_argument("--skip-trust-check", action="store_true",
                    help="only for runners other than Claude Code (Agent SDK, Managed Agents)")
    a = ap.parse_args(argv)
    root = a.root.resolve()
    snap = root / "harness" / "walls.snapshot.json"
    if snap.exists() and not a.force:
        die("already installed (harness/walls.snapshot.json exists); use --force only to reinstall on purpose")
    preflight(root, a.skip_trust_check)
    copy_tooling(root, a.force)
    merge_hooks(root)
    print("install: tooling copied, hooks and permissions written")

    r = run_loop(root, "spec.py", "verify")
    if r.returncode != 0:
        die(f"spec verify failed: {r.stderr.strip()}")
    print("install: " + r.stdout.strip())

    cases = root / "harness/evals/cases.jsonl"
    if cases.exists() and cases.read_text().strip():
        r = run_loop(root, "evals.py", "run", "--set-baseline")
        print("install: " + (r.stdout.strip() or r.stderr.strip()))
    r = run_loop(root, "checkpoint.py", "save", "--unit", "install", "--step", "installed",
                 "--note", "harness installed", "--next", "run the builder on the first open spec")
    if r.returncode != 0:
        die(f"checkpoint failed: {r.stderr.strip()}")

    r = run_loop(root, "walls.py", "snapshot")
    if r.returncode != 0:
        die(f"walls snapshot failed: {r.stderr.strip()}")
    print("install: " + r.stdout.strip() + " (taken last)")
    print("install: done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
