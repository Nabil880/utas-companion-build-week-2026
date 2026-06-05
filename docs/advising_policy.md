# Advising Policy and Curriculum Data

The Academic Advising module stores registrar-editable policy and curriculum data in the Advising app, not in Django views, templates, or Python conditionals.

## Policy structure

- `PolicyPack` is the long-lived policy container.
- `PolicyPackVersion` stores draft, published, and archived versions with effective dates and approver metadata.
- `RuleGroup` defines stable sections such as English progression, withdrawals, and prerequisites.
- `RuleDefinition` defines the stable rule code and value shape for a group.
- `RuleValue` stores the editable structured values for one policy version.
- `RuleAuditLog` records create, update, clone, publish, archive, and delete events.

Only one active published version is allowed per policy pack.

## Seeding strategy

The initial migration seeds:

- one policy pack
- one published active version
- seeded rule groups and rule definitions
- initial rule rows derived from the current advising guidance topics

If a numeric threshold or toggle is not safely inferable from the current source material, the row is still created but marked with `needs_review = true`.

## Registrar editing flow

Registrar-facing pages live under the Advising module:

- Policy overview
- Rule group editors
- Curriculum management
- Audit history

Rule values are edited through structured Django forms. Registrars never need to edit Python logic or raw templates to update policy.

## Curriculum linkage

`catalog.Course` remains the source of truth for course identity and prerequisites.

Advising adds:

- `CurriculumPlan`
- `CurriculumPlanCourse`
- `CourseAdvisingMeta`

This keeps specialization-specific curriculum mapping and advising metadata on the Advising side without polluting the catalog course table.

## Future rule evaluation

Deterministic advising evaluation should consume:

- the active published `PolicyPackVersion`
- its structured `RuleValue` rows
- curriculum mappings from `CurriculumPlanCourse`
- course metadata from `CourseAdvisingMeta`

`StudentRuleEvaluation` is already available to persist computed outcomes, explanations, severity, and the policy version used during evaluation.
