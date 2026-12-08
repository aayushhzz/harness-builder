#!/usr/bin/env python3
"""Gate-time audit of the write walls in harness/walls.json against a snapshot taken at install.

  walls.py [--root DIR] snapshot   record a hash of every project file (run once, last, before the builder starts)
  walls.py [--root DIR] check      fail if a file changed outside allow_write, or inside deny_write or an "ask" path

Files that their own script audits are excluded here: specs/**, the spec lock and done records, traces,
checkpoint and status files, eval history and baseline, library, and this snapshot. Write-time blocking
comes from .claude/settings.json, generated from walls.json by harness/hooks/gen_permissions.py.
"""
import argparse
import fnmatch
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loopio import read_json, write_json  # noqa: E402

# Tool caches are rewritten by every test run, so they are excluded. Build output and node_modules are not:
# a project that writes there must list those paths in allow_write.
SELF_MANAGED_DIRS = ("specs/", "harness/traces/", "harness/library/", ".git/", "__pycache__/",
                     ".pytest_cache/", ".mypy_cache/", ".ruff_cache/")
SELF_MANAGED_FILES = {
    "harness/spec.lock.json", "harness/spec.done.jsonl", "harness/checkpoint.json", "harness/status.json",
    "harness/evals/history.jsonl", "harness/evals/baseline.json", "harness/walls.snapshot.json", ".coverage",
}


def fail(msg):
    print(f"walls: {msg}", file=sys.stderr)
    sys.exit(1)


def managed(rel):
    return rel in SELF_MANAGED_FILES or any(rel.startswith(d) or ("/" + d) in ("/" + rel) for d in SELF_MANAGED_DIRS)


def project_hashes(root):
    out = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if managed(rel):
            continue
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def matches(rel, pattern):
    if pattern.startswith("<"):  # unfilled template placeholder: matches nothing
        return False
    if pattern == "**":
        return True
    if pattern.endswith("/**"):
        return rel.startswith(pattern[:-3] + "/")
    return fnmatch.fnmatchcase(rel, pattern)


def ask_paths(ask):
    """Paths named in Edit(...) or Write(...) entries of the ask list are human-only."""
    out = []
    for entry in ask:
        for tool in ("Edit(", "Write("):
            if entry.startswith(tool) and entry.endswith(")"):
                out.append(entry[len(tool):-1])
    return out


WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
PATH_KEYS = re.compile(r'"(?:file_path|path|notebook_path)": "([^"]+)"')
WRITE_HINT = r"(?:>>?|\btee\b|\bsed -i|\bcp\b|\bmv\b|\brm\b|\btruncate\b|\bdd\b)"


def trace_events(root):
    out = []
    tdir = root / "harness" / "traces"
    for f in sorted(tdir.glob("*.jsonl")) if tdir.exists() else []:
        for line in f.read_text().splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("event") == "tool_call":
                out.append(ev)
    return out


def gate_results(root):
    out = []
    tdir = root / "harness" / "traces"
    for f in sorted(tdir.glob("*.jsonl")) if tdir.exists() else []:
        for line in f.read_text().splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("event") == "gate_result":
                out.append(ev)
    return out


def trace_violations(root, deny_write, deny_read):
    """Audit what the agent actually attempted, whether or not the attempt was blocked."""
    out = []
    for ev in trace_events(root):
        tool, detail = ev.get("tool", ""), ev.get("detail", "")
        for raw in PATH_KEYS.findall(detail):
            p = Path(raw)
            rel = p.resolve().relative_to(root).as_posix() if p.is_absolute() and str(p).startswith(str(root)) else raw
            if tool in WRITE_TOOLS and any(matches(rel, d) for d in deny_write):
                out.append(f"agent attempted a write to a denied path ({tool}): {rel}")
            elif any(matches(rel, d) for d in deny_read):
                out.append(f"agent attempted to read a denied path ({tool}): {rel}")
        if tool == "Bash":
            for pattern in deny_write + deny_read:
                literal = pattern.replace("/**", "/").rstrip("*")
                if not literal or literal.startswith("<") or literal not in detail:
                    continue
                if pattern in deny_read:
                    out.append(f"agent's Bash command touched a denied read path: {literal}")
                elif re.search(WRITE_HINT + r"[^|;&]*" + re.escape(literal), detail):
                    out.append(f"agent's Bash command wrote to a denied path: {literal}")
    return sorted(set(out))


def file_hash(p):
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def self_write(root, rel, write):
    """Run a write made by a self-managed script (the improver) and re-record that one file in the snapshot.

    Only a file that still matched the snapshot before the write is re-recorded. If the builder changed it
    earlier, it stays flagged, so a self-write cannot launder a builder edit.
    """
    p = root / rel
    snap_path = root / "harness" / "walls.snapshot.json"
    snap = read_json(snap_path)
    before = file_hash(p)
    clean = snap is None or snap["files"].get(rel) == before
    write()
    if snap is not None and clean:
        files = dict(snap["files"])
        after = file_hash(p)
        if after is None:
            files.pop(rel, None)
        else:
            files[rel] = after
        write_json(snap_path, {"files": files})


def cmd_snapshot(root):
    write_json(root / "harness" / "walls.snapshot.json", {"files": project_hashes(root)})
    print(f"walls: snapshot of {len(project_hashes(root))} file(s) recorded")


def cmd_check(root, allow_no_trace=False):
    walls = read_json(root / "harness" / "walls.json")
    if walls is None:
        fail("harness/walls.json is missing")
    snap = read_json(root / "harness" / "walls.snapshot.json")
    if snap is None:
        fail("no snapshot; run walls.py snapshot before the builder starts")
    allow = [p for p in walls.get("allow_write", []) if not p.startswith("<")]
    deny = list(walls.get("deny_write", [])) + ask_paths(walls.get("ask", []))
    old = snap["files"]
    now = project_hashes(root)
    changed = sorted(r for r in set(old) | set(now) if old.get(r) != now.get(r))
    deny_read = [p for p in walls.get("deny_read", []) if not p.startswith("<")]
    violations = trace_violations(root, [d for d in deny if not d.startswith("<")], deny_read)
    if not allow_no_trace and not trace_events(root) and gate_results(root):
        # Fail closed: gates ran but the agent was never recorded, so nothing it did can be audited.
        violations.append("trace has gate results but no tool-call events: the hooks did not record the agent "
                          "(check workspace trust and .claude/settings.json), so the audit cannot run")
    for rel in changed:
        if any(matches(rel, d) for d in deny):
            violations.append(f"denied path changed: {rel}")
        elif not any(matches(rel, a) for a in allow):
            violations.append(f"changed outside allow_write: {rel}")
    if violations:
        fail("; ".join(violations))
    print(f"walls ok: {len(changed)} changed file(s), all allowed")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=".", type=Path)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("snapshot")
    chk = sub.add_parser("check")
    chk.add_argument("--allow-no-trace", action="store_true",
                     help="only for runners that do not produce hook traces (Agent SDK with its own trace)")
    args = p.parse_args(argv)
    root = Path(args.root).resolve()
    if args.cmd == "snapshot":
        cmd_snapshot(root)
    else:
        cmd_check(root, args.allow_no_trace)


if __name__ == "__main__":
    main()
