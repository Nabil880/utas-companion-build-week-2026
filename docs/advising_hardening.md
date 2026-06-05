# Academic Advising Hardening Notes

## Source of Truth Order

1. Transcript and merged advising snapshot data are the operational student record.
2. Deterministic rule evaluation is the source of truth for eligibility, progression, mixing, and policy-driven status.
3. Projections are deterministic draft outputs built from snapshot + policy + curriculum + course metadata.
4. AI content is advisory support only. It never replaces deterministic results.

## Scope and Permissions

- Standard advisors are scoped to their own advisees, actions, and projection runs.
- Superusers and registrar/admin-style advising roles can access broader advising records when operationally needed.
- Viewing and mutating are intentionally separated in the action detail flow.
- Policy/curriculum management remains restricted to policy-manager roles.
- Projection settings are treated as shared operational configuration and are guarded accordingly.

## Freshness and Staleness

- Student snapshots track source freshness in `source_freshness_json`.
- Evaluation runs are stale when the current evaluation-context fingerprint no longer matches the stored run.
- AI outputs are stale when their source fingerprint changes or the student/projection/action inputs change.
- Projection rows and runs are stale when their input fingerprint changes.
- Staff-facing pages now surface generated-at timestamps and stale indicators so old derived outputs are less likely to be mistaken for current truth.

## Imports

- Transcript ZIP imports preserve valid rows and record skipped/warning items in the import batch summary.
- Malformed ZIP uploads fail with a staff-facing validation message.
- Duplicate student transcripts inside the same ZIP are skipped and recorded as warnings.
- Import batches remain auditable through `AdvisingImportBatch.summary_json`.

## Projections

- Projection runs store the policy version, settings, curriculum versions, and input fingerprint used at generation time.
- Manual overrides are logged separately through `ProjectionOverrideLog`.
- Export sheets now include an explicit warning row when the projection run is stale.

## AI Boundary

- Prompt templates are centralized in `apps/advising/ai_prompts.py`.
- Structured AI inputs are assembled in `apps/advising/ai_services.py`.
- Persisted AI outputs store prompt version, model, fingerprint, and stale state.
- UI labels should continue to say AI insight, AI explanation, AI commentary, or AI draft rather than implying official decisions.

