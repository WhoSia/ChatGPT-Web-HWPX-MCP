# Extended HWPX Feature Catalog

This detailed catalog preserves the source README's feature-level documentation while the project README remains product-first. Capabilities described here are not all independent production release claims: check [PRODUCT_AUTHORITY.md](../PRODUCT_AUTHORITY.md) and exact-head CI before relying on an operation.

## Main capabilities

### Agentic compact surface: outline, form gate, transactional patch, lint, compare, tables, extract

The `HWPX_SURFACE=compact` tool list (the nine everyday tools) is extended with nine agentic tools in `hwpx_mcp/agentic/` and `hwpx_mcp/interfaces/compact_agentic.py`. They reuse the existing document maps and revision-guarded atomic engines; no second XML engine is introduced.

- `hwpx_outline` — numbered outline sections (`s1`, `s2`…) with heading level, paragraph range, char count and tables, plus the document title. Styles named `개요 N`/`Outline N`/`Heading N` become headings; otherwise Korean numbering (`제N장/절/조`, `N.`, `N.N`, `가.`, `(N)`, `①`) is read from short non-sentence lines.
- `hwpx_read(section="s3")` — reads only one outline section's paragraphs (with locators) and table grids; `offset`/`limit` page through long sections.
- `hwpx_find` — literal or regex search over body paragraphs and table cells, returning each hit's paragraph locator or cell address, outline section id and a short excerpt.
- `hwpx_form_schema` — form discovery beyond `hwpx_form`: blanks from the blank finder plus native click-here fields (python-hwpx `fields`), each with a guessed type/format (person name, date, phone, email, money, integer, business number, postal code, address, signature, long text, checkbox), required hints, and a JSON-Schema-like description.
- `hwpx_fill_form` — validates a single `values` object against the schema (unknown keys, format mismatches, impossible dates, invalid booleans, missing required) and refuses without writing on any error; on success fills inline blanks, table cells and native fields on one candidate copy, re-opens the candidate to verify every value landed, then commits one revision and returns the download link.
- `hwpx_patch` — combines text (`find`/`replace`), paragraph (`at`/`after`/`delete`), table and memo edits into one transaction: `dry_run=true` returns a paragraph/cell diff preview and plan SHA-256; `dry_run=false` runs every phase on a candidate copy, validates, and commits once. Any failure discards the candidate (full rollback).
- `hwpx_lint` — checks broken package/XML, missing font references and image binaries, unfilled `{{placeholders}}`/`○○○`/`( )`/`___`, numbering and 조문 continuity, invalid or mixed date formats, spacing, common Korean typos, empty table cells, repeated headings and outline presence; `fix=true` applies only safe whitespace/typo inline fixes in chunks, re-lints, and returns the new link.
- `hwpx_compare` — content diff of two documents: paragraph changed/added/removed (similarity-paired), table cell changes, table resize/add/remove, outline before/after and a one-line summary.
- `hwpx_table` — one table by locator or index: Markdown export, numeric column stats and 합계/총계 row verification, Markdown pipe-table fill into existing cells, and data-row sorting (numeric-aware, total rows kept fixed). Writes need the current revision and return a download link.
- `hwpx_extract` — batch label→value extraction across documents (label lines, two-cell label/value rows, checkboxes, native fields, placeholders) with optional table grids, as JSON or CSV.

Six MCP prompts (`official_draft_to_form`, `form_review_checklist`, `report_version_diff`, `meeting_notes_to_table`, `long_document_digest`, `safe_bulk_edit`) spell out the tool order for common workflows. `scripts/hwpx_local_stdio.py` runs the same compact surface over stdio for a local client. Setup and OAuth troubleshooting: [CONNECTOR_SETUP.md](CONNECTOR_SETUP.md).

### Evidence-gated rare-feature lanes and recurring UX guard (P3.34)

P3.34 does not silently promote every deferred native feature. It adds a
machine-readable registry that separates feature ancestry, current authority,
evidence requirements, and blocked semantics.

Production discovery surfaces:

- `get_rare_feature_registry`
- `evaluate_rare_feature_lane`
- `plan_rare_feature_promotion`
- `get_product_ux_regression_contract`

A promotion plan is only emitted after semantic contract, structural fixture,
native open/resave or render evidence, family regression, and primary
file-delivery regression are all present. The plan itself never changes
editing authority.

Known ambiguous semantics remain blocked even if callers claim all Boolean
evidence. In particular, smart `hp:connectLine` authoring remains preserve-only
because the available anchored native sample does not identify a reversible
geometry/transform rule. Static P3.29 managed edges remain the production
contract until stronger evidence exists.

The P3.33 user experience is now a recurring regression obligation rather than
a one-off milestone. Every production phase, and every plugin/package or host
UX change, must recheck OAuth discovery, validated revision-bound HWPX
delivery, download-byte receipt matching, and periodic Hancom open/resave
sanity. Host attachment-card rendering and in-place chat tool-catalog refresh
remain separately observed host behaviors.

### Download an HWPX from a natural-language request (P3.33)

The assistant translates the request into the existing P3.21 composition plan and
calls `generate_document`. The call creates, validates, exports and returns a named
`.hwpx` MCP resource link plus a clickable download link. `get_document_delivery_contract`
includes the plan schema and recovery contract. No new document or graph engine is used.

For existing documents, `edit_document_and_deliver` combines the existing atomic
text/paragraph edits with delivery. All other native editing families retain their
existing APIs; finish with `deliver_document`. Existing `export_document` also returns
the file/link, with its prior JSON receipt fields retained in `structuredContent`.

Downloads bind the document ID, revision, SHA-256 and expiry into a signed URL.
They read immutable revision bytes from encrypted Postgres, not mutable cache files.
Editing a document after export cannot silently change an already issued download.
Links expire after 60–900 seconds and document deletion/retention still applies.
Call `deliver_document` to renew a link; do not repeat an edit to repair delivery.
If a write commits but delivery fails, the result explicitly reports `COMMITTED`
and `RETRY_DELIVERY_ONLY` with the recoverable document ID and revision.

MCP resource delivery, a successful HTTP attachment download, ChatGPT's native
attachment rendering, and Hancom open/resave are separate evidence gates. The server
does not claim the latter two were observed. Clients without resource-link UI can
present the returned Markdown download link. See the
[OpenAI plugin result contract](https://developers.openai.com/plugins/reference)
for host result handling; no undocumented attachment metadata is invented.

Rare native features remain in an independent capability/evidence lane exposed by
the delivery contract. Promotion requires native evidence, family regressions and
the primary delivery/OAuth/Docker gates. Optional Notion/Drive/GitHub integrations
must not become dependencies of ordinary document creation or download.

Skill-Workshop 2.4.4 routing used for this release: FORGE for bounded artifacts/tests,
TRACE for actual capability use and delivery evidence. The runtime has no dependency
on a developer's local `.agents` directory or external skills being installed.

### Authenticated document lifecycle

- OAuth-protected MCP transport
- opaque document IDs
- bounded HWPX ingestion
- revision-safe mutation
- durable revision lineage
- signed export
- semantic/structure/formatting receipts

### ChatGPT-native HWPX creation

- `get_document_plan_contract` exposes the declarative composition schema.
- `validate_document_plan` checks a plan without creating bytes.
- `create_document_from_plan` compiles an ordered block plan into one validated HWPX in a single atomic creation call.
- blank-document and owned-template append modes
- ordered paragraph/heading/list/table/equation/picture/page-break/section-break blocks
- preset document setup and formatting
- block-id references such as `$block:introduction` for bookmarks, cross-references and annotations
- dependency ordering for setup, formatting, references, native TOC and annotations
- idempotent replay through `request_id`
- private-candidate build: failed plans never partially commit a document

The language model remains responsible for deciding the document's content and structure. The MCP is the deterministic compiler/backend that turns that plan into HWPX.

### HWPX editing

- paragraphs and text
- formatting and rich inline structure
- fields, hyperlinks and bookmarks
- tables
- pictures/objects
- equations
- page-margin geometry with revision/CAS protection
- paper size/orientation and section page setup
- section creation/removal
- header/footer stories and automatic page numbers
- multi-column layout and page-number restart controls
- native bullet/numbered lists and outline hierarchy
- named-style application
- table/picture/equation captions
- bookmarks, page cross-references, and Hancom-native TOC fields
- footnotes and endnotes
- anchored review memos/comments
- one- and two-level index marks
- external hyperlinks and bookmark navigation
- measured DATE/PATH/MAILMERGE/proofreading reference fields
- bounded search/slice and bulk text plans

### Legacy HWP 5.x

- read-only native HWP parsing
- common document IR
- fidelity-graded extraction
- provenance-preserving HWP→HWPX promotion where authority is sufficient

### Hancom fidelity harness

The repository includes a Windows/Hancom capture lane for renderer evidence.

Current harness components include:

- self-materialized near-wrap fixture packs
- Hancom PDF export automation
- controlled PDF rasterization and line-box extraction
- artifact custody receipts
- positive-sensitivity calibration ladders
- font-file SHA-256 custody
- cross-version environment isolation
- cross-version boundary transport adjudication

Fidelity authority is layered. Renderer-independent HWPX structural evidence is kept separate from renderer evidence. P3.16 established version-indexed exact authority for Hancom 13.0.0.3622 under the sealed environment; global cross-version promotion remains fail-closed until a second Hancom version is captured under the same non-renderer environment.

P3.17-P3.22 turn that evidence into product behavior:

- `get_production_fidelity_contract` exposes the current edit-class authority envelope.
- `assess_edit_plan_fidelity` classifies a planned edit before mutation.
- `get_document_fidelity_profile` composes document-specific structural receipts with the production contract.
- `get_page_geometry` and `apply_page_geometry` expose revision-safe page-margin editing.
- `get_document_setup` and `apply_document_setup` expose atomic paper/orientation, header/footer, page-number, section, and multi-column editing.
- `get_structured_publishing` and `apply_structured_publishing` expose native lists, named styles, captions, bookmarks, page cross-references, TOC fields, and outline hierarchy.
- Native TOC/CROSSREF authoring delegates to `python-hwpx.tools.toc_author`, whose contract is based on Hancom-authored gold documents; this repository owns the transaction, locator, custody, and regression layers rather than duplicating that field format.
- `get_annotation_apparatus` and `apply_annotation_apparatus` expose footnotes/endnotes, memos, index marks, hyperlinks/bookmarks, and measured rich reference fields for academic/report publishing.
- Annotation authoring delegates to public `python-hwpx` note/reference/field APIs where available; unsupported field grammars remain fail-closed rather than guessed.
- `create_document_from_plan` is the high-level ChatGPT-native composition surface: the LLM supplies a declarative block plan and the MCP resolves block identities, dependency order, native objects, publishing fields, validation and atomic commit.
- `get_review_workflow` and `apply_review_workflow` expose native tracked insert/delete/replace, CLICKHERE form fields, check boxes, highlights/proofreading marks, and document metadata through the same revision/CAS transaction boundary.
- Review support is deliberately fail-closed: tracked-change accept/reject, tracking-only toggles/protection passwords, radio/command-button authoring, and document-history-part authoring are not guessed.
- `get_advanced_tables` and `apply_advanced_table_edits` re-promote the earlier P2.7/P2.8 table primitives into a product layer with merge/split, row operations, width/height, borders/fills, vertical alignment, repeating headers, page-break state, and advanced-layout receipts. Arbitrary column insertion remains evidence-gated.
- `get_story_layer` and `apply_story_layer` re-promote the P3.18 header/footer/page-number primitives into section-scoped story ownership: BOTH/EVEN/ODD variants, first-page visibility policy, variant page numbering, and section-boundary story configuration.
- P3.24 does not invent a FIRST header/footer story. HWPX story variants remain BOTH/EVEN/ODD; first-page behavior is expressed through section visibility (`hideFirstHeader`, `hideFirstFooter`, `hideFirstPageNum`).
- CI materializes document-level regression corpora for general editing, document setup, structured publishing, annotation apparatus, one-shot composition, review workflow, advanced tables, and section stories.
