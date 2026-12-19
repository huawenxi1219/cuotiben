#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Block common secret patterns before they enter a commit or get pushed.

This tool only prints rule names and file names, never the matched value.
It is a local safety net, not a replacement for revoking a leaked key.
"""
import argparse
import codecs
import os
import re
import subprocess
import sys


# Patterns are intentionally stored as regex source, not as real credentials.
CONTENT_RULES = [
    ("AI API key (sk-...)", re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}", re.I)),
    ("Google API key (AIza...)", re.compile(r"AIza[0-9A-Za-z_-]{30,}")),
    ("GitHub token", re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("AWS access key id", re.compile(r"(?<![A-Z0-9])AKIA[0-9A-Z]{16}(?![A-Z0-9])")),
    ("Slack token", re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Zhipu-style key", re.compile(r"(?<![0-9A-Fa-f])[0-9a-f]{32}\.[A-Za-z0-9]{16}(?![A-Za-z0-9])")),
    ("private key block", re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
]

GENERIC_ASSIGN = re.compile(
    r"""(?ix)
    ["']?\b(
        api[_-]?key(?:[_-][a-z0-9]+)? | apikey |
        access[_-]?key(?:[_-]?id)? | secret(?:[_-]?key)? |
        client[_-]?secret | token | password | passwd | pwd
    )\b["']?\s*[:=]\s*["']([^"'\r\n]{12,})["']
    """
)
PLACEHOLDER = re.compile(
    r"(?i)^(your|my|test|demo|example|placeholder|dummy|none|null|undefined|"
    r"change|enter|replace|todo|xxx|<|\$|%)"
)

BLOCKED_BASENAMES = {"keystore_base64.txt", "ai_config.json", "pc_ai.json"}
BLOCKED_SUFFIXES = (".keystore", ".jks", ".p12", ".pfx", ".pem", ".key")


def _git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args])


def _path_rules(path):
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    base = os.path.basename(path)
    low = base.lower()
    rules = []
    if low == ".env" or (low.startswith(".env.") and low != ".env.example"):
        rules.append("environment file")
    if low.endswith(BLOCKED_SUFFIXES) or low in BLOCKED_BASENAMES:
        rules.append("private key/config file")
    if path.startswith("data/"):
        rules.append("local data directory")
    return rules


def _content_rules(data):
    # UTF-16 files (some Windows .bat/.ps1 files) are text too.
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = data.decode("utf-16", errors="replace")
    else:
        if data.startswith(codecs.BOM_UTF8):
            data = data[len(codecs.BOM_UTF8):]
        if b"\x00" in data[:8192]:
            return []  # binary image/archive/executable
        text = data.decode("utf-8", errors="replace")
    found = [name for name, rx in CONTENT_RULES if rx.search(text)]
    for m in GENERIC_ASSIGN.finditer(text):
        value = m.group(2)
        if PLACEHOLDER.search(value):
            continue
        if len(set(value)) < 6:
            continue
        if not (re.search(r"[A-Za-z]", value) and re.search(r"\d", value)):
            continue
        if any(c in value for c in " /\\<>(){}[]"):
            continue
        found.append("credential assignment")
        break
    return found


def _check(path, data, findings):
    for rule in _path_rules(path):
        findings.append((path, rule))
    for rule in _content_rules(data):
        findings.append((path, rule))


def _findings_text(findings):
    return [f" - {path}: {rule}" for path, rule in findings]


def scan_staged(root):
    raw = _git(root, "ls-files", "--stage", "-z")
    wanted = {}
    for rec in raw.split(b"\x00"):
        if not rec:
            continue
        meta, path_b = rec.split(b"\t", 1)
        mode, oid, _stage = meta.decode("ascii").split()
        if mode == "160000":
            continue  # submodule entry, not text content
        path = path_b.decode("utf-8", errors="replace")
        wanted.setdefault(oid, set()).add(path)
    findings = []
    if not wanted:
        return findings
    proc = subprocess.Popen(
        ["git", "-C", root, "cat-file", "--batch"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    try:
        for oid, paths in wanted.items():
            proc.stdin.write((oid + "\n").encode("ascii"))
            proc.stdin.flush()
            header = proc.stdout.readline().decode("ascii", errors="replace").split()
            if len(header) < 3 or header[1] != "blob":
                continue
            size = int(header[2])
            data = proc.stdout.read(size)
            proc.stdout.read(1)
            for path in sorted(paths):
                _check(path, data, findings)
    finally:
        proc.stdin.close()
        proc.wait()
    return findings


def scan_history(root):
    lines = _git(root, "rev-list", "--objects", "--all").splitlines()
    paths_by_oid = {}
    for line in lines:
        oid, _, path = line.partition(b" ")
        if len(oid) != 40 or not re.fullmatch(rb"[0-9a-f]{40}", oid):
            continue
        paths_by_oid.setdefault(oid.decode("ascii"), set()).add(
            path.decode("utf-8", errors="replace")
        )
    findings = []
    proc = subprocess.Popen(
        ["git", "-C", root, "cat-file", "--batch"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    try:
        for oid, paths in paths_by_oid.items():
            proc.stdin.write((oid + "\n").encode("ascii"))
            proc.stdin.flush()
            header = proc.stdout.readline().decode("ascii", errors="replace").split()
            if len(header) < 3:
                continue
            size = int(header[2])
            data = proc.stdout.read(size)
            proc.stdout.read(1)
            if header[1] != "blob":
                continue
            for path in sorted(paths):
                _check(path, data, findings)
    finally:
        proc.stdin.close()
        proc.wait()
    # Also scan commit messages (never print their contents).
    messages = _git(root, "log", "--all", "--format=%B%x1e").decode("utf-8", errors="replace")
    for m in messages.split("\x1e"):
        if not m.strip():
            continue
        for rule in _content_rules(m.encode("utf-8")):
            findings.append(("<commit message>", rule))
    return findings


def main():
    ap = argparse.ArgumentParser(description="Block secrets in git content (prints no secret values).")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="scan everything staged in the index")
    mode.add_argument("--history", action="store_true", help="scan all reachable history and commit messages")
    ap.add_argument("--root", default="", help="repository root (default: current git top level)")
    a = ap.parse_args()
    root = a.root or subprocess.check_output(
        ["git", "rev-parse", "--show-toplevel"]
    ).decode("utf-8").strip()
    findings = scan_staged(root) if a.staged else scan_history(root)
    if findings:
        seen = set()
        unique = []
        for f in findings:
            if f not in seen:
                seen.add(f)
                unique.append(f)
        print("BLOCKED: possible secret material detected. Contents were NOT printed.")
        for line in _findings_text(unique[:40]):
            print(line)
        if len(unique) > 40:
            print(f" ... and {len(unique) - 40} more")
        print("Remove/rotate the secret before committing or pushing.")
        return 1
    print(f"secret_guard --{'staged' if a.staged else 'history'}: OK (0 findings)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
