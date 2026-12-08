"""Shared stdlib helpers for the harness loop scripts (spec, checkpoint, evals, improve)."""
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

_SECRET = re.compile(
    r"(?is)(Bearer\s+\S+|sk-[A-Za-z0-9_-]{8,}|gh[opsur]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_-]{16,}"
    r"|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----"
    r"|\b[A-Za-z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD|PASS)\s*=\s*\S+)"
)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def scrub(text):
    return _SECRET.sub("[REDACTED]", str(text))


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_json(path, default=None):
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else default


def write_json(path, obj):
    atomic_write(path, json.dumps(obj, indent=2, sort_keys=True) + "\n")


def read_jsonl(path):
    p = Path(path)
    rows = []
    if not p.exists():
        return rows
    for line in p.read_text().splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue  # a torn line from a crash is skipped, never fatal
    return rows


def append_line(path, line):
    """Append one line to an append-only log (adds a newline first if the file lacks one)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if p.exists() and p.stat().st_size and not p.read_bytes().endswith(b"\n"):
        prefix = "\n"
    with open(p, "a") as f:
        f.write(prefix + line.rstrip("\n") + "\n")


def git_head(root):
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(root), capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (r.stdout.strip() or None) if r.returncode == 0 else None
