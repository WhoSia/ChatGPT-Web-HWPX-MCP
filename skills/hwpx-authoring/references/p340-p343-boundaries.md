# P3.40–P3.43 Boundaries and Implementation Rule

## P3.40 rendered feedback boundary

- Use **compile_semantic_callout_block** when semantic emphasis is needed; it compiles to restrained native structure instead of decorative iconography.
- Long prose inside table cells may now be repaired through the nested-paragraph alignment lane rather than left as a capability gap.
- Header-row contrast and column-width policy are editorial bundles over existing native table primitives.
- Native before/after render verification requires two valid Hancom-native capture receipts. If either side is absent, report render verification as pending rather than infer it from static structure.

## P3.41 page-composition boundary

- After real page capture exists, use **get_page_composition_contract** → **diagnose_page_composition** when page rhythm, density, whitespace, balance, or transitions matter.
- Use **plan_render_guided_page_layout** only for reviewable AGENT_PLAN actions; raster evidence alone does not authorize page-break or narrative mutation.
- After re-render, use **compare_page_composition_diagnostics** and preserve the evidence authority of both sides.
- For locator limits, repeated furniture, cross-archetype signals, human-review criteria, and polyglot semantics, follow [page composition](page-composition.md) and [evidence authority](evidence-authority.md).

## P3.42 mutation/corpus evidence boundary

- Treat **get_mutation_footprint_contract** as the package-preservation constitution. A generic success flag is weaker than a measured part footprint.
- **apply_document_design_repairs** now fails before commit when observed package-part changes escape its locator-derived expected scope.
- Use **certify_document_revision_mutation_footprint** only when an expected scope is independently known; do not invent the scope after seeing the diff.
- Use **get_corpus_evidence_contract** → **query_corpus_coverage_ledger** when making corpus-support claims. `WITHHELD` and `NOT_APPLICABLE` remain in the denominator.
- Use **query_evidence_grounded_design_generalizations** only for descriptive cross-document candidates. Frequency is not design authority and structural evidence is not visual evidence.
- Follow [mutation footprint](mutation-footprint.md), [corpus evidence](corpus-evidence.md), and [evidence authority](evidence-authority.md) for claim boundaries.

## P3.43 organization/template policy boundary

- Use **get_organization_template_adaptation_contract** before treating a house style or institutional template as a design system.
- Normalize hard/soft rules with **validate_organization_design_policy**. Hard constraints outrank preferences and corpus frequency.
- Use **plan_organization_template_migration** before mutation; source receipts must still match the current corpus registry.
- **apply_organization_template_migration** requires P3.42 footprint enforcement plus semantic/structure and immutable-part postconditions before commit.
- Use **adjudicate_cross_template_generalization** only with explicit DISCOVERY/HOLDOUT labels; WITHHELD remains in the denominator.
- Follow [organization/template policy](organization-template-policy.md), [mutation footprint](mutation-footprint.md), and [evidence authority](evidence-authority.md).

## Cross-MCP and polyglot implementation rule

- External document MCP patterns are harvested in `docs/p341-cross-mcp-architecture-harvest.md`; copy architecture lessons, not entire implementations.
- Prefer stable document-native locators over shifting block indexes for multi-step edits.
- Preserve mutation footprint: future executable page-layout repair should report which HWPX package parts changed and which remained byte-identical.
- Use pre-layout measurement when a reliable native/portable measurement primitive exists; do not rely only on post-render critique.
- Polyglot roles are semantic boundaries, not badges: Python reference/research, Rust exact geometry, TypeScript runtime/product contract, PowerShell Hancom bridge. Add another language only when it owns a real boundary.
