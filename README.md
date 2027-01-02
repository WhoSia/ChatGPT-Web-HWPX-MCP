# ChatGPT Web HWPX MCP

**Create, understand, edit, and deliver Korean Hangul documents from ChatGPT.**

[Product authority](PRODUCT_AUTHORITY.md) · [Architecture](docs/ARCHITECTURE.md) · [Feature catalog](docs/FEATURE_CATALOG.md) · [Tests](tests/) · [CI](.github/workflows/)

A remote, authenticated [Model Context Protocol](https://modelcontextprotocol.io/) server for native `.hwpx` documents. It combines structured document authoring, format-aware inspection, revision-safe editing, explicit human approval for protected changes, and secure HWPX delivery.

> **Current release evidence (2026-12-26 KST):** Render deploy `dep-dcn0854ipgvc73arsphg` serves `ca36bf3`. An authenticated ChatGPT MCP call created an eight-section report with 80 body paragraphs and eight tables; the renderer reported nine pages. A dry-run and committed mixed text/table patch returned revision 2; section readback and page 9 confirmed the changes, and a stale revision was rejected. Both signed revisions were downloaded, their SHA-256 values matched the delivery links, and all 170 paragraph locators matched; precisely two texts changed and only Contents/section0.xml differed. This is live evidence for that build, not later main commits or native Hancom acceptance. Connector schema may be cached; refresh the connection when new arguments are not visible. [Authoring guidance](skills/hwpx-authoring/SKILL.md) routes by the tools actually exposed.

## Current state — 2027-01-02 (HEAD `403592e3`)

- **Served version identity has one declaration:** `server_p2.py` `P2_VERSION` = `0.43.0-p4.18` and `core.PHASE` = `P4.18`, read as text by `hwpx_mcp/release.py` (no `VERSION` file; the unused `HWPX_PRODUCT_RELEASE` Docker env var was removed). The release smoke, `compact_server` and `p418_product` read this module; `test_workflows_do_not_hardcode_the_served_version` guards the workflows against hard-coded versions.
- **Boundary check change:** any version whose `p<minor>.<n>` is 4.14 or higher requires `p414_evidence.durable_store_reachable` (phase rule instead of the former `0.39.0-p4.14`–`0.43.0-p4.18` list).
- **Deployment record (2027-01-01):** live `main` was `8cbc450` while Render stayed on `ff7fa70`, so the boundary check reported `PRODUCTION_VERSION_STALE`; production deployment remains a separate owner step. Details: [release notes](docs/RELEASE_NOTES_VERSION_SYNC.md) · [version sync plan](docs/VERSION_SYNC_PLAN.md).

## Compact tools (main; new arguments may require deployment and connector refresh)

The production image sets `HWPX_SURFACE=compact`, so a client (Claude, ChatGPT or other) sees eighteen tools: nine everyday tools plus nine agentic tools. Six MCP workflow prompts (`official_draft_to_form`, `form_review_checklist`, `report_version_diff`, `meeting_notes_to_table`, `long_document_digest`, `safe_bulk_edit`) are listed next to them. **Connector setup, OAuth troubleshooting and local runs (Docker / stdio): [docs/CONNECTOR_SETUP.md](docs/CONNECTOR_SETUP.md).**

**Claude:** wake the free Render instance first (open `/health`), then press **Connect** once; Claude waits only 10 seconds for discovery and token responses. Every MCP/OAuth request leaves one sanitized `connector` line in the Render log that says why a token was refused. Tools carry Korean titles and read/write hints, so read-only tools can be allowed as a group.

| Tool | Does |
| --- | --- |
| `hwpx_create` | Markdown (headings, lists, tables, LaTeX math) to a new document |
| `hwpx_upload_link` | One-time browser link for your own `.hwpx` or `.hwp` (10 minutes, 8 MB); `.hwp` is converted |
| `hwpx_read` | Paragraphs, equations and table grids with edit addresses; `include_tables=false` omits grids; `section="s3"` reads one outline section only; `format="markdown"` gives reading-order text (paging counts body positions; JSON counts matching paragraphs) |
| `hwpx_edit` | Find/replace, paragraph, table (rows, columns, merge, split, shading) or margin-memo edits, keeping the formatting |
| `hwpx_form` / `hwpx_fill` | List a form's blanks (cells beside labels, `label:` lines, `{{name}}`, □) and fill them |
| `hwpx_preview` | One page as a PNG with revision/digest; optional paragraph candidates (heuristic, rhwp layout, not Hancom's) |
| `hwpx_download` / `hwpx_restore` | Fresh HWPX or image PDF link, or go back to an earlier revision |
| `hwpx_outline` / `hwpx_find` | Numbered outline sections, tables per section; locate text or a cell with its locator and section, using revision-bound continuation (saves context on long documents) |
| `hwpx_form_schema` | Guessed field types/formats (date, phone, email, money…), required hints, JSON-Schema-like spec for a form, including native click-here fields |
| `hwpx_fill_form` | Validate all values against the schema (format errors, unknown keys, missing required) then fill blanks and native fields in one atomic, verified commit |
| `hwpx_patch` | Combine text, paragraph, table and memo edits in one transaction: `dry_run=true` shows a paragraph/cell diff; `dry_run=false` commits all-or-nothing (failure rolls back everything) |
| `hwpx_lint` | Package/XML, font and image references, unfilled placeholders, numbering and 조문 continuity, invalid or mixed date formats, spacing, common typos, empty cells, repeated headings; `fix=true` applies only safe whitespace/typo fixes |
| `hwpx_compare` | Paragraph and table-cell diff between two documents (v1 vs v2), with outline sections |
| `hwpx_table` | One table: Markdown export, numeric totals and 합계 check, Markdown pipe-table fill, row sort |
| `hwpx_extract` | Batch label→value extraction (and optional table grids) from several documents, as JSON or CSV |

Without the variable the server lists historical/extended phase tools. The following extended capabilities are not all exposed on the compact production surface.

## What you can do

| Goal | Current product surface | Important boundary |
| --- | --- | --- |
| **Create a document** | Natural-language plans, `generate_document`, `run_p418_document_task` | Validate generated HWPX before delivery |
| **Understand an HWPX** | Inspect, semantic graph, document map, document workspace overview | Structural inference is not proof of Hancom rendering |
| **Prepare a change** | `prepare_document_title_change` (merged P4.19 code; production admission pending) | One tool call compiles, previews and **stages** a title edit; never executes it |
| **Approve an edit** | Separate authenticated browser review (P4.18-P3) | Only the human approves; ChatGPT tool payload cannot self-authorize |
| **Continue / deliver** | Revision history, durable commit receipts, revision-bound export | Download/read-back is verified separately; 429 or expiry must not trigger mutation replay |

### Typical workflow

1. Ask ChatGPT to create a report or inspect an existing HWPX.
2. Review its structure, requested scope and suggested changes.
3. For an approved editing capability, open the **independent browser review** when a mutation is staged.
4. After explicit approval, inspect the new revision and request its download.
5. Verify downloaded bytes and openability before relying on the final document.

The newer `get_document_workspace` view consolidates revision, history, expiry and receipt information. No one has to pass three intermediate JSON payloads merely to understand document status. These P4.19 conveniences are present on `main`; production availability and actual consumer behavior require independent live deployment verification.

## Start the server

**Requirements:** Python 3.12 recommended, a supported PostgreSQL database, and valid server-side authentication/encryption configuration. The public hosted endpoint is `https://chatgpt-web-hwpx-mcp-p0.onrender.com/mcp`; its Render hostname is historical and does not guarantee the latest `main` code is deployed.

```bash
python -m pip install -r requirements.txt
python -m hwpx_mcp.interfaces.compact_server   # production compact surface (Dockerfile CMD)
```

The production entrypoint boots `server` (OAuth/durable documents), registers the `/p418/host/review` human approval route, and serves the eighteen compact tools from `compact_surface` + `compact_core` without importing the legacy `server_p2` tool listing. `python server_p2.py` still starts the historical full tool surface (CI/regression); `HWPX_SURFACE=compact python server_p2.py` gives the same compact listing through the legacy import path.

The local command requires the deployment configuration documented by the runtime; do **not** hardcode OAuth passwords, signing keys, state encryption secrets or PostgreSQL credentials in code, tests, tool arguments or GitHub Actions logs. To connect ChatGPT, use the MCP endpoint with the configured OAuth flow; the browser-based human edit approval uses a separate authenticated host boundary.

## Repository architecture

```text
ChatGPT-Web-HWPX-MCP/
├── server.py, server_p2.py           # Protocol / legacy full-surface entrypoints
├── hwpx_mcp/interfaces/compact_server.py  # Production compact entrypoint
├── hwpx_mcp/security/auth_store.py    # Durable OAuth custody\n├── hwpx_mcp/storage/document_store.py # Durable document custody
├── hwpx_mcp/
│   ├── orchestration/               # Agent workflows, preview, staging
│   ├── interfaces/                  # MCP tool registration facades
│   ├── corpus/                      # Reusable corpus & style intelligence
│   ├── document/                    # Native document parsing primitives
│   ├── custody/                     # Capture, replay and evidence custody
│   └── probes/                      # Bounded external world-contact test CLIs
├── tests/                            # Regression and boundary tests
├── scripts/                          # Operational / compatibility tools
├── benchmarks/, corpus/, fixtures/   # Evaluation and materialization inputs
├── docs/                             # Architecture and extended catalog
└── .github/workflows/                # Human-authored CI; no bot commits
```

P4.19 migration is **merged**: the Python root now contains **89 modules** (previously 263). Legacy feature names remain intentionally supported. Keep moving modules only when it improves domain ownership and runtime operability; do not combine unrelated engines just to optimize a file-count metric. See [Architecture and migration policy](docs/ARCHITECTURE.md).

## Development and verification

```bash
python -m pytest -q
python scripts/p419_layout_audit.py
python -m py_compile server.py server_p2.py
```

The layout audit checks test location, module relocation, import backlinks and workflow test paths. Product/kernel, PostgreSQL, exact-head Docker, Windows, full lifecycle and live Render checks are separate gates. Linux tests do **not** establish Hancom-native visual fidelity; renderer evidence requires controlled Windows/Hancom capture.

- **Source of truth:** [PRODUCT_AUTHORITY.md](PRODUCT_AUTHORITY.md), with phase evidence archived in the project Drive.
- **Full feature inventory:** [docs/FEATURE_CATALOG.md](docs/FEATURE_CATALOG.md).
- **Branch policy:** development stays on `main` with small validated commits. Do not create feature branches by default; branch deletion is owner-controlled. Keep source, deployment and native certification separate.
- **Commit policy:** GitHub Actions **tests and builds only**; commits are authored by the human-connected `WhoSia` GitHub identity, never `github-actions[bot]`.
- **Release policy:** merge, native certification and production deployment are separate explicit decisions. No automatic promotion of HOLD evidence.

## Current priorities

Product quality means creating readable native reports, understanding long existing forms, editing only the intended location and handing over the committed document. Prioritize visual readability (hierarchy, table headers, padding, page breaks), source-aware page review, bounded table navigation and safe mixed edits. Exercise realistic multi-page documents through the actual compact tools and inspect the selected pages. Track approximate rhwp rendering separately from Windows Hancom re-open and independent consumer acceptance; a passing source test does not certify production.

## Open-source license, security, and releases

**License:** [MIT](LICENSE) for original source/documentation that the maintainer has rights to license. See [third-party notices](THIRD_PARTY_NOTICES.md) for package licenses, external test corpora, HWPX data and trademarks. The root license never overrides third-party restrictions.

**Security:** Report sensitive issues privately using [SECURITY.md](SECURITY.md); never paste passwords, tokens, confidential HWPX content or database URLs into GitHub issues.

**Release qualification:** Follow [production release operations](docs/RELEASE_OPERATIONS.md), including exact source SHA/Render LIVE SHA, health, authenticated create→edit→deliver→consumer-open roundtrip, dependency license/SBOM checks, and a confirmed rollback path. Source CI, operational API success, native-render fidelity and independent consumer evidence are separate claims. Do not call a merged PR a published stable release.

**Reproducible deployment:** Render uses the `main` branch and a Dockerfile, but service auto-deploy settings do not prove a new version was deployed. Inspect Render's actual deploy SHA. If the latest GitHub SHA has not deployed, the service owner may explicitly choose **Deploy → Deploy latest commit** in the Render dashboard after checking there is no pending deploy. GitHub Actions tests/builds only and never commits; development and safety branches are deleted manually by the owner.
