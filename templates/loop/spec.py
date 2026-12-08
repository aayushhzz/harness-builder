#!/usr/bin/env python3
"""One spec per file, in the project's specs/ folder. Append-only, and every spec is tested.

  spec.py [--root DIR] new "Title" --behavior "one behavior" --test "test id" --run "cmd" [--source "..."]
        create the next SPEC-### file. Its run cmd must FAIL right now (a spec starts red).
  spec.py [--root DIR] done SPEC-###   mark done. Its run cmd must PASS now. Writes a done record.
  spec.py [--root DIR] ready           every spec done with a matching done record and a passing run cmd.
  spec.py [--root DIR] list            list specs and status
  spec.py [--root DIR] verify          fail if a recorded spec was edited, deleted, or renumbered, a spec is
                                       malformed, or a spec reads 'status: done' without a done record.

Each spec file names one behavior, the test id, and the shell command that runs that test (`run:`).
harness/spec.lock.json records every spec's hash (status line excluded). The first verify records the lock.
harness/spec.done.jsonl is the audit trail: one record per successful `done`, bound to the spec's hash.
Hand-typing `status: done` leaves no record, so the spec is not ready.
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loopio import append_line, atomic_write, now, read_json, read_jsonl, write_json  # noqa: E402

FILE_RE = re.compile(r"^SPEC-(\d{3})-([a-z0-9]+(?:-[a-z0-9]+)*)\.md$")
STATUS_RE = re.compile(r"^status: (open|done)$", re.M)
RUN_TIMEOUT = 300


def fail(msg):
    print(f"spec: {msg}", file=sys.stderr)
    sys.exit(1)


def specs_dir(root):
    return root / "specs"


def lock_path(root):
    return root / "harness" / "spec.lock.json"


def done_log(root):
    return root / "harness" / "spec.done.jsonl"


def slugify(title):
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s[:60].rstrip("-") or "spec"


def hashable(text):
    """Hash the spec without its status line, so ticking it done is not an edit."""
    return hashlib.sha256(STATUS_RE.sub("status: <status>", text).encode()).hexdigest()


def status_of(text):
    m = STATUS_RE.search(text)
    return m.group(1) if m else None


def run_spec(root, cmd):
    """Run a spec's test command from the project root. Returns the exit code (124 on timeout)."""
    try:
        r = subprocess.run(["bash", "-o", "pipefail", "-c", cmd], cwd=str(root),
                           capture_output=True, timeout=RUN_TIMEOUT)
    except subprocess.TimeoutExpired:
        return 124
    return r.returncode


def run_field(text):
    m = re.search(r"^run: (.+)$", text, re.M)
    return m.group(1).strip() if m else ""


def spec_files(root):
    d = specs_dir(root)
    if not d.exists():
        return []
    stray = [p.name for p in d.iterdir() if p.is_file() and not FILE_RE.match(p.name)]
    if stray:
        fail(f"specs/ may only hold SPEC-###-slug.md files, found: {', '.join(sorted(stray))}")
    return sorted(p for p in d.iterdir() if FILE_RE.match(p.name))


def validate(path):
    text = path.read_text()
    m = FILE_RE.match(path.name)
    if not text.startswith(f"# SPEC-{m.group(1)}: "):
        fail(f"{path.name}: first line must be '# SPEC-{m.group(1)}: <title>'")
    if status_of(text) is None:
        fail(f"{path.name}: needs a 'status: open' or 'status: done' line")
    for field in ("source:", "test:", "run:"):
        if not re.search(rf"^{field} \S", text, re.M):
            fail(f"{path.name}: needs a '{field}' line with a value")
    if "## Behavior" not in text or "## Acceptance" not in text:
        fail(f"{path.name}: needs '## Behavior' and '## Acceptance' sections")
    behavior = text.split("## Behavior", 1)[1].split("## Acceptance", 1)[0].strip()
    if not behavior:
        fail(f"{path.name}: '## Behavior' is empty")
    if not re.search(r"^- \[[ x]\] \S", text, re.M):
        fail(f"{path.name}: '## Acceptance' needs at least one '- [ ]' check")


def current(root):
    """Return {file name: (hash, text)} for every spec. Fails on malformed files or number gaps."""
    nums, out = [], {}
    for p in spec_files(root):
        validate(p)
        nums.append(int(FILE_RE.match(p.name).group(1)))
        out[p.name] = (hashable(p.read_text()), p.read_text())
    if nums != list(range(1, len(nums) + 1)):
        fail("spec numbers must run SPEC-001, SPEC-002, ... with no gaps")
    return out


def check(root):
    cur = current(root)
    lock = read_json(lock_path(root))
    recorded = lock["specs"] if lock else []
    if len(cur) < len(recorded):
        fail(f"{len(recorded) - len(cur)} recorded spec(s) were deleted")
    for old, name in zip(recorded, sorted(cur)):
        if old["file"] != name:
            fail(f"{old['file']} was renamed, renumbered or reordered; only append new specs")
        if old["sha"] != cur[name][0]:
            fail(f"{name} was edited; specs are append-only. Add a new spec that supersedes it")
    return cur, recorded


def has_done_record(root, name, sha):
    return any(r.get("file") == name and r.get("sha") == sha and r.get("exit") == 0
               for r in read_jsonl(done_log(root)))


def record(root, cur):
    write_json(lock_path(root), {"specs": [{"file": n, "sha": cur[n][0]} for n in sorted(cur)]})


def find(root, sid, cur):
    matches = [n for n in cur if n.startswith(sid.upper() + "-")]
    if not matches:
        fail(f"{sid} not found in specs/")
    return matches[0]


def cmd_new(root, a):
    if "\n" in a.behavior.strip():
        fail("--behavior must be one line: one behavior per spec (split it into another spec)")
    title = " ".join(a.title.split())
    behavior = " ".join(a.behavior.split())
    test = " ".join(a.test.split())
    run = " ".join(a.run.split())
    source = " ".join((a.source or "").split()) or "project requirements"
    if not (title and behavior and test and run):
        fail("title, --behavior, --test and --run are required and must not be empty")
    if len(behavior) > 300:
        fail("--behavior must be at most 300 characters (split it into another spec)")
    cur, _ = check(root)
    code = run_spec(root, run)
    if code == 0:
        fail(f"'{run}' already passes; a spec must start red, so write its test first and make it fail")
    num = len(cur) + 1
    name = f"SPEC-{num:03d}-{slugify(title)}.md"
    body = (
        f"# SPEC-{num:03d}: {title}\n\n"
        f"status: open\n"
        f"source: {source}\n"
        f"test: {test}\n"
        f"run: {run}\n"
        f"red_when_created: yes (exit {code})\n\n"
        f"## Behavior\n{behavior}\n\n"
        f"## Acceptance\n- [ ] The run command above exits 0 (checked by spec.py done)\n"
    )
    atomic_write(specs_dir(root) / name, body)
    cur, _ = check(root)
    record(root, cur)
    print(name)


def cmd_done(root, sid):
    cur, _ = check(root)
    name = find(root, sid, cur)
    path = specs_dir(root) / name
    text = path.read_text()
    code = run_spec(root, run_field(text))
    if code != 0:
        fail(f"{name}: its run command still fails (exit {code}); not marking it done")
    new_text = STATUS_RE.sub("status: done", text, count=1)
    atomic_write(path, new_text)
    append_line(done_log(root), json.dumps({"file": name, "sha": hashable(new_text), "exit": code,
                                            "ts": now()}, sort_keys=True))
    print(f"{name} done")


def audit_status(root, cur):
    """Every spec that reads done must have a done record for its current hash."""
    problems = []
    for name, (sha, text) in sorted(cur.items()):
        if status_of(text) == "done" and not has_done_record(root, name, sha):
            problems.append(f"{name}: status is done but there is no spec.py done record (edited by hand?)")
    return problems


def cmd_ready(root):
    cur, _ = check(root)
    if not cur:
        fail("no specs in specs/")
    bad = audit_status(root, cur)
    for name, (sha, text) in sorted(cur.items()):
        if status_of(text) != "done":
            bad.append(f"{name}: status is open")
            continue
        if name in [b.split(":")[0] for b in bad]:
            continue
        code = run_spec(root, run_field(text))
        if code != 0:
            bad.append(f"{name}: run command exits {code}")
    if bad:
        fail("not ready: " + "; ".join(bad))
    print(f"spec ready: {len(cur)} of {len(cur)} done and passing")


def cmd_list(root):
    for p in spec_files(root):
        validate(p)
        print(f"{status_of(p.read_text()):5} {p.name}")


def cmd_verify(root):
    cur, recorded = check(root)
    problems = audit_status(root, cur)
    if problems:
        fail("; ".join(problems))
    if not recorded:
        record(root, cur)
        print(f"spec ok: recorded {len(cur)} spec file(s) (first run)")
    else:
        print(f"spec ok: {len(recorded)} recorded, {len(cur) - len(recorded)} new")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=".", type=Path)
    sub = p.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("title")
    n.add_argument("--behavior", required=True)
    n.add_argument("--test", required=True)
    n.add_argument("--run", required=True)
    n.add_argument("--source", default="")
    d = sub.add_parser("done")
    d.add_argument("spec_id")
    sub.add_parser("ready")
    sub.add_parser("list")
    sub.add_parser("verify")
    args = p.parse_args(argv)
    root = Path(args.root).resolve()
    if args.cmd == "new":
        cmd_new(root, args)
    elif args.cmd == "done":
        cmd_done(root, args.spec_id)
    elif args.cmd == "ready":
        cmd_ready(root)
    elif args.cmd == "list":
        cmd_list(root)
    else:
        cmd_verify(root)


if __name__ == "__main__":
    main()
