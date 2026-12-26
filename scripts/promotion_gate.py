#!/usr/bin/env python3
"""Version-promotion gate for ChatGPT Web HWPX MCP (stdlib only, read-only).

Answers one question in one line: does the served product version in
``server_p2.py`` (``P2_VERSION`` / ``core.PHASE``) still describe the work
that landed on ``main``?

    PROMOTE_RECOMMENDED (P4.32)  objective trigger reached -> bump now
    DRIFT_DETECTED               bookkeeping disagrees with the served version
    HOLD_RECORDED                a PROMOTION_DECISION.md HOLD names this HEAD
    OK                           in sync and below every trigger

Exit code: 0 for OK / HOLD_RECORDED, 1 for PROMOTE_RECOMMENDED / DRIFT_DETECTED.
It only runs ``git`` read commands and reads files; it never writes the repo.

Usage:
    python3 scripts/promotion_gate.py [--repo PATH] [--threshold 5]
                                      [--json] [--major] [--explain]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

VERSION_FILE = "server_p2.py"
VERSION_RE = re.compile(r'^P2_VERSION\s*=\s*["\']([^"\']+)["\']', re.M)
PHASE_RE = re.compile(r'^core\.PHASE\s*=\s*["\']([^"\']+)["\']', re.M)
PHASE_VALUE_RE = re.compile(r'^P(\d+)\.(\d+)$', re.I)
PHASE_MENTION_RE = re.compile(r'\bP(\d+)\.(\d+)\b')

# Runtime paths: a commit touching any of these changes what the server does.
BEHAVIORAL_PATHS = (
    "server_p2.py", "server.py", "hwpx_mcp", "Dockerfile",
    "requirements.txt", "requirements-dev.txt", "render.yaml",
    "p414_evidence_store.sql",
)
TOOL_FILES = (
    "hwpx_mcp/interfaces/compact_surface.py",
    "hwpx_mcp/interfaces/compact_agentic.py",
)
PROMPTS_FILE = "hwpx_mcp/agentic/prompts.py"
DECISION_FILES = ("PROMOTION_DECISION.md", "docs/PROMOTION_DECISION.md")
AUTHORITY_FILE = "PRODUCT_AUTHORITY.md"
README_FILE = "README.md"
CHANGELOG_FILE = "CHANGELOG.md"


def _git(repo: Path, *args: str) -> str:
    """Run one read-only git command; return stdout or '' when it fails."""
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def parse_phase(text: str) -> tuple[int, int] | None:
    m = PHASE_VALUE_RE.match((text or "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def format_phase(value: tuple[int, int]) -> str:
    return f"P{value[0]}.{value[1]}"


def read_version(repo: Path) -> dict:
    text = (repo / VERSION_FILE).read_text(encoding="utf-8", errors="replace")
    version = VERSION_RE.search(text)
    phase = PHASE_RE.search(text)
    if not version or not phase:
        raise SystemExit(f"promotion_gate: P2_VERSION or core.PHASE not found in {VERSION_FILE}")
    suffix = version.group(1).rsplit("-", 1)[-1]
    return {
        "product_version": version.group(1),
        "phase": phase.group(1),
        "phase_value": parse_phase(phase.group(1)),
        "version_suffix": suffix,
        "suffix_matches_phase": suffix.lower() == phase.group(1).lower(),
    }


def find_bump_commit(repo: Path) -> dict:
    """The most recent commit that changed a ``P2_VERSION = ...`` line."""
    line = _git(repo, "log", "-n", "1", "--format=%H%x09%cI%x09%s",
                "-G", r"^P2_VERSION\s*=", "--", VERSION_FILE).strip()
    if not line:
        return {"sha": None, "date": None, "subject": None}
    sha, date, subject = (line.split("\t", 2) + ["", ""])[:3]
    return {"sha": sha, "date": date, "subject": subject}


def commits_since(repo: Path, since: str) -> dict:
    total = _git(repo, "rev-list", "--count", f"{since}..HEAD").strip()
    first_parent = _git(repo, "rev-list", "--count", "--first-parent", f"{since}..HEAD").strip()
    behavioral = _git(repo, "rev-list", "--count", f"{since}..HEAD", "--", *BEHAVIORAL_PATHS).strip()
    return {
        "total": int(total or 0),
        "first_parent": int(first_parent or 0),
        "behavioral": int(behavioral or 0),
    }


def _show(repo: Path, rev: str, path: str) -> str:
    return _git(repo, "show", f"{rev}:{path}")


def _read(repo: Path, rev: str | None, path: str) -> str:
    """Text of a file at ``rev`` (git object) or in the working tree; '' when absent."""
    if rev is not None:
        return _show(repo, rev, path)
    try:
        return (repo / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def tool_surface(repo: Path, rev: str | None) -> dict:
    """Served compact tools and MCP prompts at a revision (working tree if None)."""
    tools: list[str] = []
    for path in TOOL_FILES:
        tools += re.findall(r"^\s*def (hwpx_\w+)\(", _read(repo, rev, path), re.M)
    prompts = re.findall(r'"name":\s*"([^"]+)"', _read(repo, rev, PROMPTS_FILE))
    return {"tools": sorted(set(tools)), "prompts": sorted(set(prompts))}


def doc_phase_mentions(repo: Path) -> dict:
    """Highest P<x>.<y> direction marker in current root docs, phase doc names and workflow names.

    Rules/policy docs (e.g. docs/PROMOTION_AND_SQL_WORKFLOW.md) mention example phase
    numbers, so only root docs' text, docs/P4xx_*.md file names and .github/workflows/p4xx-*.yml
    file names count as directions.
    """
    best = None
    best_at = None

    def consider(value: tuple[int, int], where: str) -> None:
        nonlocal best, best_at
        if best is None or value > best:
            best, best_at = value, where

    for path in sorted(repo.glob("*.md")):
        if path.name in DECISION_FILES:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            for m in PHASE_MENTION_RE.finditer(line):
                consider((int(m.group(1)), int(m.group(2))), f"{path.name}:{number}")
    for path in sorted((repo / "docs").glob("P*_*.md")):
        m = re.match(r"P(\d)(\d+)_", path.name)
        if m:
            consider((int(m.group(1)), int(m.group(2))), f"docs/{path.name}")
    for path in sorted((repo / ".github/workflows").glob("p*.yml")):
        m = re.match(r"p(\d)(\d+)[a-z0-9-]*\.yml$", path.name, re.I)
        if m and int(m.group(1)) == 4:
            consider((4, int(m.group(2))), f".github/workflows/{path.name}")
    return {
        "max_phase": format_phase(best) if best else None,
        "max_phase_value": best,
        "at": best_at,
    }


def parity(repo: Path, version: dict) -> dict:
    """Entry-doc / changelog agreement with the served version (read-only)."""
    authority = repo / AUTHORITY_FILE
    authority_block = ""
    if authority.is_file():
        text = authority.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^##\s+Current product line.*?$", text, re.M)
        if m:
            rest = text[m.end():]
            nxt = re.search(r"^##\s+", rest, re.M)
            authority_block = rest[: nxt.start()] if nxt else rest
    needle = (version["product_version"].lower(), version["phase"].lower())

    def mentions(block: str) -> bool:
        low = block.lower()
        return any(n in low for n in needle)

    changelog = repo / CHANGELOG_FILE
    changelog_text = changelog.read_text(encoding="utf-8", errors="replace") if changelog.is_file() else ""
    readme = repo / README_FILE
    readme_text = readme.read_text(encoding="utf-8", errors="replace") if readme.is_file() else ""
    return {
        "authority_section_found": bool(authority_block),
        "authority_mentions_current_version": mentions(authority_block),
        "changelog_exists": changelog.is_file(),
        "changelog_mentions_current_version": mentions(changelog_text),
        "readme_mentions_current_version": mentions(readme_text),
    }


def hold_receipt(repo: Path, head_short: str) -> str | None:
    """A PROMOTION_DECISION.md HOLD line that names this HEAD records a deliberate hold."""
    for name in DECISION_FILES:
        path = repo / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "HOLD" in line.upper() and head_short and head_short in line:
                return line.strip()
    return None


def next_version(version: dict, doc_max: tuple[int, int] | None, major: bool) -> dict:
    base = version["phase_value"]
    if doc_max and doc_max > base:
        base = doc_max
    phase = (base[0] + 1, 0) if major else (base[0], base[1] + 1)
    parts = version["product_version"].split("-", 1)[0].split(".")
    minor = parts[1] if len(parts) > 1 and parts[1].isdigit() else None
    if major:
        product = "1.0.0"
    elif minor is not None:
        product = ".".join([parts[0], str(int(minor) + 1), parts[2] if len(parts) > 2 else "0"])
    else:
        product = version["product_version"]
    return {"phase": format_phase(phase), "product_version": f"{product}-{format_phase(phase).lower()}"}


def evaluate(repo: Path, threshold: int = 5, major: bool = False, minor: bool = False) -> dict:
    repo = repo.resolve()
    head = _git(repo, "rev-parse", "HEAD").strip()
    head_short = head[:7]
    version = read_version(repo)
    bump = find_bump_commit(repo)
    since = commits_since(repo, bump["sha"]) if bump["sha"] else {"total": 0, "first_parent": 0, "behavioral": 0}
    now = tool_surface(repo, None)
    before = tool_surface(repo, bump["sha"]) if bump["sha"] else {"tools": [], "prompts": []}
    new_tools = sorted(set(now["tools"]) - set(before["tools"]))
    new_prompts = sorted(set(now["prompts"]) - set(before["prompts"]))
    # Tool-surface contract break: the served compact tool list was replaced
    # (old tools gone, or a surface that did not exist at the bump now serves tools).
    removed_tools = sorted(set(before["tools"]) - set(now["tools"]))
    surface_replaced = bool(removed_tools) or (not before["tools"] and bool(now["tools"]))
    surface_break = surface_replaced and not minor
    docs = doc_phase_mentions(repo)
    docs_ahead = bool(docs["max_phase_value"] and version["phase_value"]
                      and docs["max_phase_value"] > version["phase_value"])
    checks = parity(repo, version)
    major_mode = major or surface_break
    nxt = next_version(version, docs["max_phase_value"], major_mode)

    triggers: list[str] = []
    if since["behavioral"] >= threshold:
        triggers.append(f"behavioral_commits={since['behavioral']}>=threshold({threshold})")
    if new_tools:
        triggers.append(f"new_tools={len(new_tools)}")
    if new_prompts:
        triggers.append(f"new_prompts={len(new_prompts)}")
    if surface_replaced:
        triggers.append(f"surface_break(removed={len(removed_tools)},new={len(new_tools)})")

    drift: list[str] = []
    if not version["suffix_matches_phase"]:
        drift.append(f"version_suffix={version['version_suffix']}!=phase={version['phase']}")
    if docs_ahead:
        drift.append(f"docs_phase={docs['max_phase']}>{version['phase']} ({docs['at']})")
    if not checks["authority_mentions_current_version"]:
        drift.append("PRODUCT_AUTHORITY current line does not state the served version")
    if not checks["changelog_exists"]:
        drift.append("CHANGELOG.md missing")
    elif not checks["changelog_mentions_current_version"]:
        drift.append("CHANGELOG.md does not state the served version")

    hold = hold_receipt(repo, head_short)
    if triggers and hold:
        verdict = "HOLD_RECORDED"
        detail = f"{version['product_version']} ({version['phase']}) held at {head_short}: {hold}"
        hint = "record the next promotion as soon as the HOLD reason clears; re-run this gate."
    elif triggers:
        verdict = f"PROMOTE_RECOMMENDED ({nxt['phase']})"
        detail = (f"served {version['product_version']} ({version['phase']}, bumped {bump['date'][:10] if bump['date'] else '?'} "
                  f"{bump['sha'][:7] if bump['sha'] else '?'}) is behind: "
                  f"{since['total']} commits ({since['behavioral']} behavioral) since bump; "
                  f"+{len(new_tools)} tools, +{len(new_prompts)} prompts; docs reach {docs['max_phase'] or version['phase']}"
                  f"{' · tool surface replaced → major epoch' if major_mode and (surface_break or major) else ''}")
        hint = (f"bump P2_VERSION=\"{nxt['product_version']}\" + core.PHASE=\"{nxt['phase']}\" in {VERSION_FILE}, "
                f"add a {CHANGELOG_FILE} entry, state it under PRODUCT_AUTHORITY.md 'Current product line', "
                f"then re-run this gate and tag {nxt['phase'].lower()}.")
    elif drift:
        verdict = "DRIFT_DETECTED"
        detail = "; ".join(drift)
        hint = (f"make bookkeeping agree with the served {version['product_version']} ({version['phase']}): "
                f"fix PRODUCT_AUTHORITY/CHANGELOG or promote to {nxt['phase']}.")
    else:
        verdict = "OK"
        detail = (f"served {version['product_version']} ({version['phase']}) in sync; "
                  f"{since['behavioral']} behavioral commits since bump (< {threshold})")
        hint = "no promotion due; after the next tool/schema change or 5 behavioral commits, re-run this gate."

    return {
        "verdict": verdict,
        "detail": detail,
        "hint": hint,
        "head": head,
        "version": version,
        "bump": bump,
        "since": since,
        "tools": {"count": len(now["tools"]), "names": now["tools"], "new_since_bump": new_tools,
                  "removed_since_bump": removed_tools, "surface_replaced": surface_replaced},
        "prompts": {"count": len(now["prompts"]), "names": now["prompts"], "new_since_bump": new_prompts},
        "docs": docs,
        "parity": checks,
        "drift": drift,
        "triggers": triggers,
        "hold": hold,
        "next": nxt,
        "major_rule": major_mode,
        "threshold": threshold,
        "major": major,
        "minor": minor,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=".", help="git repository root (default: current directory)")
    parser.add_argument("--threshold", type=int, default=5,
                        help="behavioral commits since the last version bump that require a promotion decision (default 5)")
    parser.add_argument("--major", action="store_true", help="recommend the next major epoch (P<n+1>.0) instead of P<x>.<y+1>")
    parser.add_argument("--minor", action="store_true", help="force the incremental candidate even when the tool surface was replaced")
    parser.add_argument("--json", action="store_true", help="print the full machine-readable result")
    parser.add_argument("--explain", action="store_true", help="print triggers, drift and parity checks")
    args = parser.parse_args(argv)

    result = evaluate(Path(args.repo), threshold=args.threshold, major=args.major, minor=args.minor)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result["verdict"])
        print(f"  {result['detail']}")
        if args.explain:
            print("  triggers:", ", ".join(result["triggers"]) or "-")
            print("  drift:", "; ".join(result["drift"]) or "-")
            print("  parity:", json.dumps(result["parity"], ensure_ascii=False))
            print("  next:", json.dumps(result["next"], ensure_ascii=False))
        print(f"→ {result['hint']}")
    return 0 if result["verdict"] in {"OK", "HOLD_RECORDED"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
