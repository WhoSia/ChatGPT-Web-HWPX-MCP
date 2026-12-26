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
4. Update the version-pinned assertions that would otherwise fail CI: `scripts/verify_production_boundary.py` allowed set, `scripts/p418_release_smoke.py`, and the workflow lines in `.github/workflows/{p1-ci,p414-ci,p415-ci,p418-ci,p1-remote}.yml` (owner-side edit; the GitHub App has no `workflows` permission). Re-run `python3 scripts/promotion_gate.py` -> must print `OK`; commit; `git tag -a p<phase> -m "<P2_VERSION>"`; push with the tag.

Render deploy, native Hancom acceptance and a stable GitHub Release remain separate gates (`docs/RELEASE_OPERATIONS.md`). A promotion never claims deployment.

## 5. Anti-stall rule

When T1 or T2 fires, the very next commit must either promote (section 4) or add one line to
`PROMOTION_DECISION.md`:

```
HOLD (P4.32) — waiting for owner review — @<HEAD short sha>
```

The gate returns `HOLD_RECORDED` only for that exact HEAD; any new commit expires the HOLD and asks again.

## 6. Token-frugal research workflow (SQL index, stdlib only)

Use SQL when the question spans **> 16 KB docs or > 200 files**; otherwise native read/grep is cheaper.

```sh
# once per session; DB stays OUTSIDE the repo
python3 research_sql.py index <repo> --db /tmp/research.db

python3 research_sql.py fts "hwpx_patch" -k 3 --budget 4096 --content snippet --format compact --db /tmp/research.db
python3 research_sql.py symbols --name hwpx_patch --lang python --limit 10 --db /tmp/research.db
python3 research_sql.py query --sql "SELECT kind, COUNT(*), SUM(size) FROM files GROUP BY kind" --db /tmp/research.db
python3 research_sql.py checkpoint --db /tmp/research.db      # < 2 KB resume card
python3 research_sql.py check-fresh --db /tmp/research.db     # (size, mtime) -> re-hash changed only
```

- Read only the top 3-5 hits and only the file at the returned line. Never dump a whole doc that a query can answer.
- At a session boundary, carry the `< 2 KB` checkpoint, not a prose summary of the repo.
- Numbers quoted in docs must match a SQL re-aggregation of the index.
- Stale slice -> re-index; never quote a stale section.

## 7. Entry-doc budget

- `CLAUDE.md` <= 5 KB, `README.md` <= 12 KB, `## Current product line` block <= 2 KB (one screen).
- That block always states: served version + phase, last bump sha/date, gate verdict, next action.
- Deep detail goes to `docs/` or Drive, not the repository root.
