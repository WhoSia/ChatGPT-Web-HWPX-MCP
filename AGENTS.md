# AGENTS.md — ChatGPT Web HWPX MCP (thin router)

Every agent (Claude, Codex, GPT, Gemini, local models, humans) follows the same repository rules:
**`CLAUDE.md` is the one instruction file — read it first.** This file only routes; it states no
rule of its own and never overrides `CLAUDE.md` or `PRODUCT_AUTHORITY.md`.

## Where things are
- Rules, product intent, before-push checks: `CLAUDE.md`.
- Product source of truth: `PRODUCT_AUTHORITY.md`; architecture/migration: `docs/ARCHITECTURE.md`; feature inventory: `docs/FEATURE_CATALOG.md`.
- Stack: Python 3.12 MCP server (`server.py`, `server_p2.py`, `hwpx_mcp/`) with Rust (`rust/`, std-only) and strict TypeScript (`contracts/*.ts`, `scripts/*_cli.ts`) tooling; MIT.
- Verification (README "Development and verification"): `python -m pytest -q`, `python scripts/p419_layout_audit.py`, `python -m py_compile server.py server_p2.py`.
- Release / promotion / security: `docs/RELEASE_OPERATIONS.md`, `docs/PROMOTION_AND_SQL_WORKFLOW.md`, `SECURITY.md`.
- Shared cross-agent harness: WhoSia/dispatch-hub `rules/HARNESS_INDEX.json` — read only the routed slice; this repository's own contract stays authoritative.

## Anti-Drift & Lean Context (H33)
- Pin at start (immutable across compactions): write 3–5 lines once — `GOAL` (exact user outcome), `KEEP/BAN` (hard constraints & exact IDs/terms), `VERIFY` (done criteria) — never paraphrase from summary memory; re-read the pinned block after any compaction/long gap.
- Log short, pointer-first: ≤1 line per step (`fact + ID/path/commit/hash + delta`); no prose recaps, pasted outputs, or stacked history (details live in Git/Drive/receipt).
- Read lean, preserve essence: load JSON/TOC/targeted diffs before full files; never trim hard constraints, exact numbers, or user prohibitions to save tokens.
