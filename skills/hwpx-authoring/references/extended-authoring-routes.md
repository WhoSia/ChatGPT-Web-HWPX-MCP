## Extended authoring routes (legacy/full server)

| Task | Path |
|---|---|
| New component-based document (P4.8) | **get_component_authoring_contract** → **create_component_document_and_deliver**; preflight **compile_document_components**, blockers with **plan_component_repairs**. See [semantic component lane](semantic-component-lane.md). |
| Mixed narrative + equations/tables/drawings (P4.7) | **get_authoring_v2_contract** → **compile_unified_authoring_plan** → **create_unified_document_and_deliver**; math frontier **inspect_equation_render_frontier**. See [unified authoring lane](unified-authoring-lane.md). |
| Equations, tables, drawings or a mixed native change (P4.6) | **get_native_authoring_contract**, **inspect_native_authoring_capabilities**, **compile_native_authoring_bundle** → **apply_native_authoring_bundle**; low-level **apply_equation_edits**, **apply_table_edits**, **apply_drawing_layer** only when the bundle cannot express it. See [native authoring lane](native-authoring-lane.md). |
| Full professional design | Tool economy below. See [professional design workflow](professional-design-workflow.md). |
| Page rhythm/density/balance (P3.41) | **get_page_composition_contract** → **diagnose_page_composition** → **plan_render_guided_page_layout** → **compare_page_composition_diagnostics**. See [page composition](page-composition.md). |
| Preservation / corpus evidence (P3.42) | **get_mutation_footprint_contract**, **certify_document_revision_mutation_footprint**, **get_corpus_evidence_contract**, **query_corpus_coverage_ledger**, **query_evidence_grounded_design_generalizations**. See [mutation footprint](mutation-footprint.md) and [corpus evidence](corpus-evidence.md). |
| House style / institutional template (P3.43) | **get_organization_template_adaptation_contract**, **validate_organization_design_policy**, **plan_organization_template_migration**, **apply_organization_template_migration**, **adjudicate_cross_template_generalization**. See [organization/template policy](organization-template-policy.md). |
| Finished professional document (P3.44) | **get_autonomous_authoring_contract** → **start_autonomous_professional_authoring**, recover with **get_autonomous_authoring_run**, resume with **resume_autonomous_professional_authoring**. See [autonomous authoring](autonomous-authoring.md). |
| Multi-step runtime (P3.45) | **get_document_transaction_runtime_contract**, **get_document_runtime_capabilities**, **validate_document_runtime_extension**, **compile_document_transaction**, **get_document_transaction_run**, **advance_document_transaction**, **resolve_document_transaction_external**, **abort_document_transaction**, **replay_document_transaction**, **get_document_transaction_observability**. See [document transaction runtime](document-transaction-runtime.md). |

P3.40–P3.43 claim boundaries and the polyglot implementation rule live in [P3.40–P3.43 boundaries](p340-p343-boundaries.md).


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

Low-level formatting/table edits are repair escape hatches only.

