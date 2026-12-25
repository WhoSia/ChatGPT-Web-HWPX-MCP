# Professional Document Design Workflow

## Required workflow

1. **Classify the document archetype** before choosing fonts, colors, or table styling.
2. **Plan semantic roles and narrative order**: title, summary, key judgment, sections, tables/callouts, conclusion, references.
3. Call **prepare_authoring_strategy**. Treat its design-system directives as the default contract.
4. Use **create_rich_document_and_deliver** for the first native artifact. Prefer a high-level rich plan over many low-level formatting calls.
5. Call **diagnose_document_design** before treating a structurally valid file as visually successful.
6. When page capture exists, call **diagnose_rendered_document_design** so validated page geometry is layered over the static diagnosis. Keep non-Hancom render evidence explicitly below Hancom-native world contact.
7. Call **plan_executable_document_design_repairs**. Prefer native, locator-bound repairs for table reading geometry, padding, header contrast, section separators, and safe column-width rebalancing.
8. Apply the bounded plan with **apply_document_design_repairs**. P3.42 requires a measured mutation-footprint certificate and fail-closed preservation-grade enforcement before the atomic commit. Do not reinterpret AGENT_PLAN actions as automatic mutation authority.
9. Inspect the returned `mutation_footprint`; for bounded design repair require `TARGETED_PARTS_ONLY` unless the contract explicitly says otherwise.
10. Re-render when native render authority is available, diagnose again, and use **compare_document_design_diagnostics** for before/after evidence. A package-preservation PASS is not a native-render improvement claim.
11. Deliver only after native validity and the relevant design gates are satisfied or the user accepts remaining warnings.

## Tool economy

For normal professional authoring, prefer:

1. get_document_design_intelligence_contract
2. prepare_authoring_strategy
3. create_rich_document_and_deliver
4. diagnose_document_design
5. diagnose_rendered_document_design when page evidence exists
6. plan_executable_document_design_repairs
7. apply_document_design_repairs
8. get_mutation_footprint_contract / certify_document_revision_mutation_footprint when auditing durable revisions
9. compare_document_design_diagnostics after re-render

Use apply_formatting/apply_table_edits/apply_advanced_table_edits only as repair escape hatches or when the user explicitly requests low-level control.
