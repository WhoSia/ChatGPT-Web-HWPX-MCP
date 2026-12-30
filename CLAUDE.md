# Claude instructions — ChatGPT Web HWPX MCP

The product is a remote MCP server that lets a person make and edit Hangul documents from a web chat. Claude is developing it for the owner (GitHub `WhoSia`). Judge work by what a person can now do with a real document, not by receipts, gates or phase records.

## Repository rules
- `main` only. No feature branches, PRs, history rewrite or commits made by GitHub Actions. Branch deletion is the owner's.
- Author and Committer: `WhoSia <71053804+WhoSia@users.noreply.github.com>`. No `Co-Authored-By` or other AI trailer. Check `git log -1 --format='%an <%ae> | %cn%n%B'` after committing.
- Small complete commits, pushed often. No new numbered phase labels; describe the change.
- New repo tooling (gates, indexes, preflights, visual generators) goes in Rust under `rust/` (std-only) or strict TypeScript (`contracts/*.ts` + `scripts/*_cli.ts`), not Python; The owner wants Python's share to shrink: new document rules and engine logic go in strict TypeScript (run under the Node already in the image, as `contracts/pii_scan.ts` does), with Python only as the MCP/storage adapter. Version bump checks: `scripts/promotion_gate.py` + the version-pin preflight in `docs/PROMOTION_AND_SQL_WORKFLOW.md`.
- This repository is public: no private documents, chat logs or third-party HWP files in it.

## What the deployed server is
- `HWPX_SURFACE=compact` (Dockerfile) serves the few tools in `hwpx_mcp/interfaces/compact_surface.py`. New capability goes there as an argument of an existing tool when it fits, a new tool only when it does not. Do not re-expose the old phase tools.
- Engines: python-hwpx edits, rhwp (WASM under Node) renders and converts `.hwp`, resvg rasterizes.
- Host is a free 512 MB instance. The renderer alone reaches ~330 MB on a large form, so renderer runs are serialized (`render/page_image.py`). Measure memory before adding anything that holds pages or files.
- Do not add AGPL dependencies (PyMuPDF was rejected) or import anything missing from `requirements.txt`.

## Before pushing
1. `python -m pytest tests --ignore=tests/test_client.py` (needs Postgres and `P12_*`, `P1_*` secrets; eight P3.45–P3.47 tests need compiled binaries and fail without them).
2. Call the changed tool through a running server, and look at the rendered page with your own eyes. Use a real form, not only a synthetic one.
3. Start the server from a clean environment built from `requirements.txt` when imports change.
4. `tests/test_p414_docker_layer_budget.py` limits `RUN` lines in the Dockerfile.

Deploys are manual (Render, auto-deploy off) and need the owner's approval.

## Lessons from the owner's corrections
- Hangul's equation editor is not LaTeX. `rm` stays upright until `it`; brackets that should grow need `LEFT`/`RIGHT`; `&` aligns columns in `cases` (do not fake it with `~`); a backtick is a quarter space, `~` a full one; a boxed formula is padded as ``box{` … `}``. A LaTeX command the converter refuses leaves raw source in the document, so test new commands.
- People bring their own `.hwpx` or `.hwp` forms. Keeping their formatting matters more than generating pretty new documents.
- Recurring asks from the earlier development chats: keep forms with nested tables and merged cells intact when editing them; created documents should look as finished as a Word or PDF report (table padding, visible hierarchy); commit often.
- Body text carries no defensive sentences and no unverified page citations; uncertainty belongs in a memo.
- Compare with other HWP MCP servers on actual tasks (form filling, `.hwp` input, preview, PDF, long reports, structural editing). Inspect their source and regression contracts, not just README claims. Reuse permissively licensed code when useful, retain applicable copyright and license notices, pin upstream versions, and avoid copying non-permissive code or private sample documents. Prefer integrating engines over rebuilding the same parser.
- Current peer references: [rhwp](https://github.com/edwardkim/rhwp/tree/d29161a12171a8dab4982089752b25414fd2bd4f) (native editing, result cursors, changed pages); [treesoop/hwp-mcp](https://github.com/treesoop/hwp-mcp/tree/781fc3fd81a8b9c6ec100e446f333247e3e5ab37) (direct SVG rendering, local engine tools); [lidge-hwp](https://github.com/lidge-ai/lidge-hwp/tree/7fd4c10b1b91ad4bb198f11af330d429b34ba254) (single-document transaction, selected-page snapshots, editor integration). All three inspected revisions use MIT; recheck licensing of any bundled dependency.
- [kordoc](https://github.com/chrisryugj/kordoc/tree/d4265c0d4fe12435a51d52ff0168a92a4dcd93be) (MIT, TypeScript) is the leading peer as of 2026-12-31: parsing HWP/PDF/scans, official-document generation and checks, form filling, redaction, old/new comparison tables. Compare against it first.
- Next priorities: native table/paragraph editing capability, accurate page-to-source mapping, bounded table windows and searches, and document delivery inside ChatGPT. Test with multi-page, merged-cell and nested-table inputs, not one-line synthetic documents. Record runtime, memory, fidelity and failures; do not claim peer superiority until equivalent tasks have been run.
- Keep a concise handoff in the existing Notion development log and store public-safe evidence in the project's Drive artifacts folder. Never report a local test as production acceptance.
- Report in Korean, plainly: what now works, what does not, what the owner must do.
