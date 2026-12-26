# Version Promotion & SQL Research Workflow (tight)

One page. If a rule here is ambiguous, the gate command below is the tiebreaker.

## 1. Single source of truth (4 places, same version)

| Where | Field | Example |
| --- | --- | --- |
| `server_p2.py` | `P2_VERSION = "0.<minor>.0-p<phase>"` and `core.PHASE = "P<epoch>.<n>"` | `0.44.0-p4.32` / `P4.32` |
| `CHANGELOG.md` | newest heading equals `P2_VERSION` | `## 0.44.0-p4.32 — YYYY-MM-DD` |
| `PRODUCT_AUTHORITY.md` | `## Current product line — <date>` first bullet states the same version | `- **Served:** 0.44.0-p4.32 (P4.32)` |
| git tag | `p<phase>` annotated on the promotion commit | `p4.32` |

`/health` reports `version = P2_VERSION` and `phase = core.PHASE`. Notion phase notes and `docs/` are mirrors, never the source.

## 2. Promotion triggers — ANY one, measured since the last bump

Run `git rev-list <bump>..HEAD` and count:

- **T1 Capability changed** — a new `hwpx_*` tool, a new argument on the compact surface, a new MCP prompt, a new route or schema (`/upload`, `/pdf`, `/mcp`).
- **T2 Behavioral accumulation** — **>= 5** commits touching runtime paths (`server_p2.py`, `server.py`, `hwpx_mcp/`, `Dockerfile`, `requirements*.txt`, `render.yaml`, `*.sql`).
- **T3 Verified fix** — a bug fixed and observed on a running server (not only unit tests).
- **T4 Token-budget win** — verified >= 20% cut in compact tool schema + `INSTRUCTIONS` bytes for the same capability.
- **T5 Milestone closed** — a research unit / `docs/P4xx` acceptance landed; it must be followed by PROMOTE or a HOLD receipt.

Not triggers: "feels big enough", "phase docs exist", docs/tests-only commits.

## 3. P4.x vs P5.0 (deterministic)

- **P4.<n+1>** — the next *unused* phase number (never reuse a number already named in docs/commits/Notion): additive tools, arguments, fixes, performance, docs.
- **P5.0** (new epoch) — only when one of:
  1. the compact served tool list is replaced or renamed so a client must re-discover tools (breaking tool-surface contract), or
  2. an entry/protocol contract breaks (OAuth flow or `/mcp` transport incompatible), or
  3. the owner declares a deliberate product-generation cut.
- Adding tools, arguments, routes, dependencies or tests is **never** by itself major.
- The gate detects rule 1 from git: a tool removed since the bump, or a surface that did not exist at the bump now serving tools -> major epoch candidate; `--minor` forces the incremental candidate.
- Product string: minor + 1 from the last promoted string, suffix = new phase. Incremental `0.43.0-p4.18` -> P4.32 -> `0.44.0-p4.32`. Major -> `1.0.0-p5.0`.

## 4. Promotion gate — 4 steps, one small commit (WhoSia author/committer, no AI trailers)

1. `python3 scripts/promotion_gate.py` -> `PROMOTE_RECOMMENDED (P<next>)` (or the owner chose to promote).
2. Edit `server_p2.py` `P2_VERSION` + `core.PHASE` (and `hwpx_mcp/orchestration/p418_product.py` `PRODUCT`/`PHASE`).
3. Add the `CHANGELOG.md` entry and update the first bullet of `PRODUCT_AUTHORITY.md` -> `## Current product line`.
4. Update the version-pinned assertions that would otherwise fail CI. The strict-TypeScript preflight lists them mechanically — compile `contracts/version_pins.ts` + `scripts/version_pin_cli.ts` (`tsc --strict --target ES2022 --module commonjs --rootDir . --outDir .tmp/version-pin-ts`), then `node .tmp/version-pin-ts/scripts/version_pin_cli.js --repo . --to <P2_VERSION>`: it names every executable file that still pins the old identity (`server_p2.py`, `hwpx_mcp/orchestration/p418_product.py`, `scripts/verify_production_boundary.py`, `scripts/p418_release_smoke.py`, `Dockerfile`, `tests/test_client.py`, and the workflow lines in `.github/workflows/{p1-ci,p414-ci,p415-ci,p418-ci,p1-remote}.yml` — workflow edits are owner-side; the GitHub App has no `workflows` permission) and exits 0 only when each names the target; after the bump `--from <old version>` lists leftovers. Re-run `python3 scripts/promotion_gate.py` -> must print `OK`; commit; `git tag -a p<phase> -m "<P2_VERSION>"`; push with the tag.

Render deploy, native Hancom acceptance and a stable GitHub Release remain separate gates (`docs/RELEASE_OPERATIONS.md`). A promotion never claims deployment.

## 5. Anti-stall rule

When T1 or T2 fires, the very next commit must either promote (section 4) or add one line to
`PROMOTION_DECISION.md`:

```
HOLD (P4.32) — waiting for owner review — @<HEAD short sha>
```

The gate returns `HOLD_RECORDED` only for that exact HEAD; any new commit expires the HOLD and asks again.

## 6. Token-frugal research workflow (Rust structured index, zero-dependency)

Use the index when the question spans **> 16 KB docs or > 200 files**; otherwise native read/grep is cheaper. `rust/repo_index` is std-only (no crates), keeps its store OUTSIDE the repo and never writes to the tree:

```sh
cargo build --release --manifest-path rust/repo_index/Cargo.toml
RI=rust/repo_index/target/release/repo-index

$RI index . --store /tmp/repo.idx                                 # 888 files -> ~5,300 chunks, ~5,500 symbols
$RI search "hwpx_patch" --store /tmp/repo.idx -k 3 --budget 4096  # path:line + snippet, BM25, hard budget
$RI symbols hwpx_patch --store /tmp/repo.idx                      # definition file:line [kind], ~60 B
$RI stats --store /tmp/repo.idx [--json]
$RI check-fresh . --store /tmp/repo.idx                           # (size, mtime) -> hash only changed files; exit 1 if stale/new/missing
$RI checkpoint --store /tmp/repo.idx                              # < 2 KB resume card
```

- Read only the top 3-5 hits and only the file at the returned line. Never dump a whole doc that a query can answer.
- At a session boundary, carry the `< 2 KB` checkpoint, not a prose summary of the repo.
- Numbers quoted in docs must match a re-aggregation of the index (`stats`).
- Stale slice -> re-index; never quote a stale section.
- The earlier Python prototype (`research_sql.py`) is not shipped in this repository; the Rust CLI above is the in-repo implementation.

## 7. Entry-doc budget

- `CLAUDE.md` <= 5 KB, `README.md` <= 12 KB, `## Current product line` block <= 2 KB (one screen).
- That block always states: served version + phase, last bump sha/date, gate verdict, next action.
- Deep detail goes to `docs/` or Drive, not the repository root.

## 8. Language and scope defaults (Ponytail)

- **New repo tooling** (gates, indexes, preflights, visual generators): Rust under `rust/` (std-only; no crates unless measured necessary) or strict TypeScript (`contracts/*.ts` + `scripts/*_cli.ts`, `tsc --strict`). Python stays for the product server (`server_p2.py`, `hwpx_mcp/**`).
- **Only what the problem needs**: extend an existing tool or argument before adding a new one. No dependency, generated artifact or store in the repository root; temporary stores live in `/tmp` or git-ignored `.tmp/` and are deleted after use.
- **Summary-first reads**: answer with a gate verdict, a `repo-index search/symbols` result or a bounded slice before opening a whole file.
- **Zero-drift preflight for a version push**: `python3 scripts/promotion_gate.py` (books) and the version-pin preflight in section 4 (executable pins) are green in the same push as the bump.
