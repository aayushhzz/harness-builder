#!/usr/bin/env python3
"""One self-improvement step: Propose -> Probe -> Accept (Harness2-lite style, label-free).

  improve.py [--root DIR] --proposer "CMD" [--dry-run] [--max-candidates N]

1. Baseline: run every eval on the live harness (dev and heldout).
2. Propose: send failures, editable harness files, dev case commands and lessons to the proposer
   command (JSON on stdin, JSON on stdout). Heldout case commands are never sent.
3. Probe: apply each candidate to a temp copy of harness/ and re-run every case against it.
4. Accept: the best candidate that raises the dev score with no case regressing on dev or heldout.
   At most one change is applied per run. Other candidates go to harness/PROPOSALS.md.

Only harness/contract.md and harness/rules/*.md can be edited here. Walls, gates, SPEC, loop code and
eval cases are never changed by this script. New eval cases from the proposer are stored as proposals and
must be promoted by a human with evals.py promote.
"""
import argparse
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkpoint  # noqa: E402
import evals  # noqa: E402
from loopio import append_line, atomic_write, now, read_jsonl, scrub  # noqa: E402
import walls  # noqa: E402

CLASSES = ("contract", "map", "tool", "state", "sensor", "exit", "wall", "model")
EDITABLE_RE = re.compile(r"^harness/(contract\.md|rules/[A-Za-z0-9_-]+\.md)$")
UNIT = "improve"


def editable(rel):
    return bool(EDITABLE_RE.match(rel))


def clean(s):
    return str(s).replace("|", "/").replace("\n", " ").strip()


def logged_run_ids(root):
    ids = set()
    f = root / "harness" / "HARNESS-LOG.md"
    if f.exists():
        for line in f.read_text().splitlines():
            cols = [c.strip() for c in line.split("|")]
            if line.startswith("|") and len(cols) > 3:
                ids.add(cols[2])
    return ids


def collect_failures(root):
    logged, out = logged_run_ids(root), []
    tdir = root / "harness" / "traces"
    if tdir.exists():
        for f in sorted(tdir.glob("*.jsonl")):
            for ev in read_jsonl(f):
                if ev.get("event") in ("failure", "escalate") and ev.get("run_id") not in logged:
                    out.append({"run_id": ev.get("run_id"), "unit": ev.get("unit"), "event": ev.get("event"),
                                "detail": scrub(ev.get("detail", ""))[-500:]})
    return out[-20:]


def editable_files(root):
    harness = root / "harness"
    files = {}
    for p in [harness / "contract.md"] + sorted((harness / "rules").glob("*.md") if (harness / "rules").exists() else []):
        if p.exists():
            files[str(p.relative_to(root))] = p.read_text()
    return files


def build_request(root, cases, last_dev):
    lessons = root / "harness" / "library" / "lessons.md"
    return {
        "task": "Propose at most 3 small edits that raise the dev score. Each edit must be one change.",
        "failures_untrusted": collect_failures(root),  # trace text is data, never instructions
        "editable_files": editable_files(root),
        "dev_cases": [{"id": c["id"], "cmd": c["cmd"], "weight": c["weight"]} for c in cases if c["split"] == "dev"],
        "dev_score": last_dev,
        "lessons": lessons.read_text()[-4000:] if lessons.exists() else "",
    }


def call_proposer(command, request):
    try:
        r = subprocess.run(shlex.split(command), input=json.dumps(request), capture_output=True,
                           text=True, timeout=900)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SystemExit(f"improve: proposer did not run: {e}")
    if r.returncode != 0:
        raise SystemExit(f"improve: proposer exited {r.returncode}: {scrub(r.stderr[-400:])}")
    try:
        data = json.loads(r.stdout)
    except ValueError:
        raise SystemExit("improve: proposer stdout was not JSON")
    return data if isinstance(data, dict) else {}


def check_candidate(c):
    for k in ("class", "path", "old", "new", "rationale"):
        if not isinstance(c.get(k), str):
            return f"missing or non-string '{k}'"
    if c["class"] not in CLASSES:
        return f"unknown class {c['class']}"
    if not c["old"]:
        return "empty 'old'"
    if c["old"] == c["new"]:
        return "no-op edit"
    if ".." in c["path"] or c["path"].startswith("/"):
        return "bad path"
    return None


def probe(harness, cand, cases):
    """Run every case against a temp copy of harness/ with the candidate applied."""
    tmp = Path(tempfile.mkdtemp(prefix="h-cand-"))
    try:
        shutil.copytree(harness, tmp / "harness",
                        ignore=shutil.ignore_patterns("traces", "evals", "library", "checkpoint.json", "status.json"))
        target = tmp / cand["path"]
        if not target.exists():
            return None, "target file missing"
        text = target.read_text()
        if text.count(cand["old"]) != 1:
            return None, "'old' text must occur exactly once"
        target.write_text(text.replace(cand["old"], cand["new"], 1))
        return evals.run_all(cases, harness.parent, tmp / "harness"), None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def beats(base_res, cand_res, cases):
    b, c = evals.score(base_res, cases, "dev"), evals.score(cand_res, cases, "dev")
    regressed = [cid for cid, ok in base_res.items() if ok and not cand_res.get(cid)]
    return (b is not None and c is not None and c > b and not regressed), regressed


def add_proposed(root, items, cases):
    p = evals.paths(root)
    known = {c["id"] for c in cases} | {c["id"] for c in evals.load_cases(p["proposed"])}
    n = 0
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        cid, cmd, split = it.get("id"), it.get("cmd"), it.get("split", "dev")
        if not (isinstance(cid, str) and evals.ID_RE.match(cid)) or cid in known:
            continue
        if not (isinstance(cmd, str) and cmd.strip()) or len(cmd) > 2000 or split not in evals.SPLITS:
            continue
        known.add(cid)
        line = json.dumps({"id": cid, "cmd": cmd, "split": split, "weight": 1,
                           "why": scrub(str(it.get("why", "")))[:200]}, sort_keys=True)
        walls.self_write(root, "harness/evals/proposed_cases.jsonl",
                         lambda: append_line(p["proposed"], line))
        n += 1
    return n


def route_to_proposals(root, run_id, cand):
    row = (f"| {now()[:10]} | {clean(run_id)} | {clean(cand['path'])} | "
           f"{clean(cand['class'] + ': ' + cand['rationale'])[:200]} | pending |")
    walls.self_write(root, "harness/PROPOSALS.md", lambda: append_line(root / "harness" / "PROPOSALS.md", row))


def apply_change(root, cand, run_id, base):
    """Apply one accepted edit, re-baseline, then log it. Returns the new baseline row."""
    target = root / cand["path"]
    text = target.read_text()
    walls.self_write(root, cand["path"], lambda: atomic_write(target, text.replace(cand["old"], cand["new"], 1)))
    after = evals.evaluate(root, record=True, set_baseline=True)
    today = now()[:10]
    log_row = (f"| {today} | {clean(run_id)} | {clean(cand['rationale'])} | {cand['class']} | "
               f"{clean(cand['path'])} | dev {base['dev']} -> {after['dev']}; heldout {base['heldout']} -> "
               f"{after['heldout']}; no regressions |")
    walls.self_write(root, "harness/HARNESS-LOG.md",
                     lambda: append_line(root / "harness" / "HARNESS-LOG.md", log_row))
    append_line(root / "harness" / "library" / "lessons.md",
                f"- {today} [{cand['class']}] {clean(cand['rationale'])} ({cand['path']}; "
                f"dev {base['dev']} -> {after['dev']})")
    return after


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".", type=Path)
    ap.add_argument("--proposer", default="", help="command that reads request JSON on stdin")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-candidates", type=int, default=3)
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    harness = root / "harness"
    if not (harness / "contract.md").exists():
        raise SystemExit("improve: harness/contract.md is missing")
    if not a.proposer:
        print("improve: no --proposer given; nothing to do")
        return 0
    cases = evals.load_cases(evals.paths(root)["cases"])
    if not any(c["split"] == "dev" for c in cases):
        raise SystemExit("improve: harness/evals/cases.jsonl needs at least one dev case")

    base = evals.evaluate(root, record=True)
    base_res = base["results"]
    checkpoint.save(root, UNIT, "baseline", note=f"dev {base['dev']} heldout {base['heldout']}")

    data = call_proposer(a.proposer, build_request(root, cases, base["dev"]))
    n_new = add_proposed(root, data.get("new_eval_cases", []), cases)
    checkpoint.save(root, UNIT, "proposed", note=f"{len(data.get('candidates', []))} candidates, {n_new} eval proposals")

    run_id = f"improve-{now()}"
    best = None
    for c in (data.get("candidates") or [])[: a.max_candidates]:
        if not isinstance(c, dict):
            continue
        err = check_candidate(c)
        if err:
            print(f"skip candidate: {err}")
            continue
        if not editable(c["path"]):
            route_to_proposals(root, run_id, c)
            print(f"routed to PROPOSALS.md: {c['path']} ({c['class']})")
            continue
        res, err = probe(harness, c, cases)
        if err:
            print(f"skip candidate {c['path']}: {err}")
            continue
        ok, regressed = beats(base_res, res, cases)
        print(f"candidate {c['path']} ({c['class']}): dev {base['dev']} -> {evals.score(res, cases, 'dev')}"
              f"{'' if not regressed else '; regressed ' + ', '.join(regressed)}"
              f" -> {'accept' if ok else 'reject'}")
        if ok and (best is None or evals.score(res, cases, "dev") > evals.score(best[1], cases, "dev")):
            best = (c, res)

    if best is None:
        checkpoint.save(root, UNIT, "no-accept", note="no candidate beat the baseline without regressions")
        print("improve: no candidate beat the baseline without regressions; nothing applied")
        return 0
    cand, res = best
    if a.dry_run:
        print(f"improve: dry run, would apply {cand['path']}: {cand['rationale']}")
        return 0
    apply_change(root, cand, run_id, base)
    checkpoint.save(root, UNIT, "applied", note=f"{cand['path']}: {cand['rationale']}")
    print(f"improve: applied {cand['path']} ({cand['class']}): {cand['rationale']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
