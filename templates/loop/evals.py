#!/usr/bin/env python3
"""Project evals: dev and heldout splits plus trace-derived metrics.

Cases live in harness/evals/cases.jsonl, one JSON object per line:
  {"id": "unit-tests", "cmd": "python3 -m pytest -q", "weight": 1, "split": "dev"}
A case passes when its cmd exits 0. cmd runs from the project root with HARNESS_DIR set to the
harness directory under test. "heldout" cases are reported but never shown to the proposer.

  evals.py [--root DIR] [--harness-dir DIR] run [--set-baseline]   run all cases, append harness/evals/history.jsonl
  evals.py [--root DIR] compare                                    live run vs the saved baseline
  evals.py [--root DIR] promote ID                                 move a proposed case into cases.jsonl (only if it fails now)
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loopio import append_line, atomic_write, git_head, now, read_json, read_jsonl, write_json  # noqa: E402

DEFAULT_TIMEOUT = int(os.environ.get("HARNESS_EVAL_TIMEOUT", "300"))
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,39}$")
SPLITS = ("dev", "heldout")


def fail(msg):
    print(f"evals: {msg}", file=sys.stderr)
    sys.exit(1)


def paths(root):
    base = root / "harness" / "evals"
    return {"cases": base / "cases.jsonl", "proposed": base / "proposed_cases.jsonl",
            "history": base / "history.jsonl", "baseline": base / "baseline.json"}


def load_cases(path):
    cases, seen = [], set()
    if not Path(path).exists():
        return cases
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        c = json.loads(line)
        c.setdefault("weight", 1)
        c.setdefault("split", "dev")
        if not ID_RE.match(str(c.get("id", ""))) or c["id"] in seen:
            fail(f"bad or duplicate case id: {c.get('id')!r}")
        if not str(c.get("cmd", "")).strip() or c["split"] not in SPLITS:
            fail(f"case {c['id']} needs a cmd and split dev|heldout")
        seen.add(c["id"])
        cases.append(c)
    return cases


def run_case(case, root, harness_dir):
    env = dict(os.environ, HARNESS_DIR=str(harness_dir))
    try:
        r = subprocess.run(["bash", "-o", "pipefail", "-c", case["cmd"]], cwd=str(root), env=env,
                           capture_output=True, timeout=int(case.get("timeout", DEFAULT_TIMEOUT)))
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0


def run_all(cases, root, harness_dir):
    return {c["id"]: run_case(c, root, harness_dir) for c in cases}


def score(results, cases, split):
    sel = [c for c in cases if c["split"] == split]
    total = sum(float(c["weight"]) for c in sel)
    if not total:
        return None
    return round(sum(float(c["weight"]) for c in sel if results.get(c["id"])) / total, 4)


def trace_metrics(traces_dir):
    """A run passes only if none of its gate_result events failed (skips are ignored)."""
    final, calls, errors, escalations = {}, 0, 0, 0
    if traces_dir.exists():
        for f in sorted(traces_dir.glob("*.jsonl")):
            for ev in read_jsonl(f):
                kind, run = ev.get("event"), ev.get("run_id", "")
                if kind == "tool_call":
                    calls += 1
                    errors += int(ev.get("status") == "error")
                elif kind == "gate_result" and ev.get("status") in ("pass", "fail"):
                    if ev["status"] == "fail" or final.get(run) == "fail":
                        final[run] = "fail"
                    else:
                        final[run] = "pass"
                elif kind == "escalate":
                    escalations += 1
    runs = len(final)
    return {
        "runs": runs,
        "gate_pass_rate": round(sum(s == "pass" for s in final.values()) / runs, 4) if runs else None,
        "escalations": escalations,
        "tool_calls": calls,
        "tool_error_rate": round(errors / calls, 4) if calls else None,
    }


def evaluate(root, harness_dir=None, record=True, set_baseline=False):
    p = paths(root)
    cases = load_cases(p["cases"])
    harness_dir = Path(harness_dir or root / "harness").resolve()
    results = run_all(cases, root, harness_dir)
    row = {"ts": now(), "git_head": git_head(root),
           "dev": score(results, cases, "dev"), "heldout": score(results, cases, "heldout"),
           "results": results, "traces": trace_metrics(root / "harness" / "traces")}
    if record:
        append_line(p["history"], json.dumps(row, sort_keys=True))
    if set_baseline:
        write_json(p["baseline"], row)
    return row


def cmd_run(root, a):
    row = evaluate(root, a.harness_dir, record=True, set_baseline=a.set_baseline)
    print(f"evals: dev {row['dev']}  heldout {row['heldout']}  "
          f"({sum(row['results'].values())}/{len(row['results'])} passing)"
          + ("  [baseline saved]" if a.set_baseline else ""))


def cmd_compare(root):
    p = paths(root)
    base = read_json(p["baseline"])
    hist = read_jsonl(p["history"])
    if not base or not hist:
        fail("need a baseline and a history row: run evals.py run --set-baseline")
    last = hist[-1]
    print(f"dev {base['dev']} -> {last['dev']}   heldout {base['heldout']} -> {last['heldout']}")
    for cid, ok in last["results"].items():
        if base["results"].get(cid) and not ok:
            print(f"REGRESSED {cid}")


def cmd_promote(root, cid):
    p = paths(root)
    proposed = load_cases(p["proposed"])
    match = [c for c in proposed if c["id"] == cid]
    if not match:
        fail(f"{cid} is not in proposed_cases.jsonl")
    if any(c["id"] == cid for c in load_cases(p["cases"])):
        fail(f"{cid} is already in cases.jsonl")
    case = match[0]
    if run_case(case, root, root / "harness"):
        fail(f"{cid} passes on the current code; a new eval must fail now to catch the failure it came from")
    append_line(p["cases"], json.dumps(case, sort_keys=True))
    atomic_write(p["proposed"], "".join(json.dumps(c, sort_keys=True) + "\n" for c in proposed if c["id"] != cid))
    print(f"promoted {cid}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".", type=Path)
    ap.add_argument("--harness-dir", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--set-baseline", action="store_true")
    sub.add_parser("compare")
    pr = sub.add_parser("promote")
    pr.add_argument("id")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    if a.cmd == "run":
        cmd_run(root, a)
    elif a.cmd == "compare":
        cmd_compare(root)
    else:
        cmd_promote(root, a.id)


if __name__ == "__main__":
    main()
