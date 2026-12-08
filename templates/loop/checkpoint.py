#!/usr/bin/env python3
"""Checkpoint a harness run so an interrupted run resumes at the right step.

  checkpoint.py [--root DIR] save --unit ID --step NAME [--status running|paused|escalate|done] [--note TEXT] [--next TEXT]
  checkpoint.py [--root DIR] resume   print the saved state and the NEXT action (exit 0 even when none exists)

State lives in harness/checkpoint.json (gitignored). Written atomically; keeps the last 20 steps.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loopio import git_head, now, read_json, scrub, write_json  # noqa: E402

STATUSES = ("running", "paused", "escalate", "done")


def ckpt_path(root):
    return root / "harness" / "checkpoint.json"


def spec_sha(root):
    """Hash of every spec file in specs/, so a checkpoint notices spec changes."""
    d = root / "specs"
    if not d.exists():
        return None
    h = hashlib.sha256()
    for p in sorted(d.glob("SPEC-*.md")):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def save(root, unit, step, status="running", note="", next_action=""):
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    prev = read_json(ckpt_path(root), {}) or {}
    history = (prev.get("history") or [])[-19:]
    history.append({"ts": now(), "unit": unit, "step": step, "status": status})
    write_json(ckpt_path(root), {
        "unit": unit, "step": step, "status": status,
        "note": scrub(note), "next": scrub(next_action),
        "git_head": git_head(root), "spec_sha": spec_sha(root), "ts": now(),
        "history": history,
    })


def cmd_save(root, a):
    save(root, a.unit, a.step, a.status, a.note or "", a.next or "")
    print(f"checkpoint saved: {a.unit} / {a.step} ({a.status})")


def cmd_resume(root):
    state = read_json(ckpt_path(root))
    if not state:
        print("no checkpoint: start at contract step 1")
        return
    print(json.dumps({k: v for k, v in state.items() if k != "history"}, indent=2))
    if state.get("status") == "done":
        nxt = "already done; nothing to resume"
    elif state.get("status") == "escalate":
        nxt = "escalated: stop and wait for a human before resuming"
    else:
        nxt = state.get("next") or f"resume unit {state.get('unit')} after step '{state.get('step')}'"
    if state.get("spec_sha") != spec_sha(root):
        print("WARN: specs/ changed since this checkpoint; run spec.py verify")
    if state.get("git_head") and git_head(root) != state["git_head"]:
        print("WARN: git HEAD moved since this checkpoint")
    print("NEXT:", nxt)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=".", type=Path)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("save")
    s.add_argument("--unit", required=True)
    s.add_argument("--step", required=True)
    s.add_argument("--status", default="running", choices=STATUSES)
    s.add_argument("--note", default="")
    s.add_argument("--next", default="")
    sub.add_parser("resume")
    args = p.parse_args(argv)
    root = Path(args.root).resolve()
    if args.cmd == "save":
        cmd_save(root, args)
    else:
        cmd_resume(root)


if __name__ == "__main__":
    main()
