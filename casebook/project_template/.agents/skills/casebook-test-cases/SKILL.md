---
name: casebook-test-cases
description: Generate, extend, and review Casebook YAML test cases from product requirements, PRDs, API notes, UI specs, or issue descriptions. Use when converting requirements in docs/ into structured files under releases/, updating existing YAML cases, checking coverage, or validating output against schema/test-case-schema.json.
---

# Casebook Test Case Skill

Use this skill to turn requirements into structured YAML test cases that can be viewed and edited with Casebook.

## Inputs

- Read requirement material from `docs/` first. Treat Markdown, text notes, copied PRD sections, API descriptions, UI behavior notes, and screenshots converted to text as requirement sources.
- Read `schema/test-case-schema.json` before writing cases. The schema is the source of truth for required fields, allowed enum values, and extra-field restrictions.
- Inspect existing files under `releases/` before adding cases. Reuse the local naming style, metadata style, tags, and ID prefix where possible.
- If updating an existing feature, preserve existing case IDs unless the user explicitly asks to rename or delete them.
- When present, inspect `.casebook/ai.yaml` for the requirements directory and existing context or executor bindings. Use these as project context; change runtime configuration only when the task calls for it.

## Output Location

- Write generated test cases under `releases/`.
- Use one YAML file per focused feature or feature slice.
- Prefer paths like `releases/<version-or-module>/<feature>.yaml`.
- Keep `releases/example/` for scaffold examples only. Do not put real project cases under `example`.

## Required YAML Shape

Each YAML file must contain exactly these top-level sections:

```yaml
metadata:
  module: "Module name"
  feature: "Feature name"
  owner: "owner"
  last_reviewed: "YYYY-MM-DD"
  tags: [tag1, tag2]

test_cases:
  - id: "TC_FEATURE_001"
    title: "Verify a clear behavior"
    description: "Explain the scenario or risk being covered."
    priority: "P0"
    type: "functional"
    preconditions:
      - Required starting state
    steps:
      - Perform one business action
    expected_results:
      - Observable system result
    tags: [smoke]
    auto: false
```

Allowed case fields are `id`, `title`, `description`, `priority`, `type`, `preconditions`, `steps`, `expected_results`, `tags`, and `auto`. Do not invent extra fields.

Allowed `priority` values are `P0`, `P1`, and `P2`.

Allowed `type` values are `functional`, `ui`, `security`, `performance`, `accessibility`, `business`, `other`, and `data-consistency`.

## Requirement Reading Workflow

1. Identify the feature boundary: module, feature, actors, entry points, and affected pages or APIs.
2. Extract explicit rules: inputs, outputs, validation rules, state transitions, permissions, limits, async jobs, error messages, data persistence, and side effects.
3. Infer implicit risks a tester would check: missing permissions, duplicate submissions, stale data, boundary values, partial failure, concurrency, retry behavior, fallback behavior, and compatibility with existing states.
4. Separate confirmed requirements from assumptions. Cover confirmed behavior in cases. Only add assumption-based cases when they are high-risk and label them with a clear description.
5. Prefer user-visible or contract-visible assertions. Expected results should be observable through UI, API response, database/state change, emitted event, file output, audit log, or downstream side effect.

## Scenario Design Rules

- Cover the main happy path first.
- Add negative paths for invalid input, missing required fields, permission denial, unsupported state, duplicate records, and exceeded limits.
- Add boundary cases for numeric limits, string lengths, pagination sizes, date ranges, list counts, and enum values.
- Add state-transition cases when behavior depends on status, workflow stage, previous operations, or async progress.
- Add data-consistency cases when one action must refresh lists, details, counts, history, cache, search index, or related records.
- Add security cases for authorization, tenant isolation, sensitive data exposure, and destructive actions.
- Add performance cases only when the requirement includes volume, latency, export/import size, batch operation, or large-user behavior.
- Add accessibility or UI cases when the requirement explicitly changes layout, interaction, keyboard flow, copy, empty states, disabled states, or error presentation.

## Execution Readiness

- Keep each case focused on one behavior or coherent state transition. Multiple assertions may verify that behavior; unrelated behaviors should remain separate cases.
- In `preconditions`, describe the required state and a reproducible way to prepare its data. A prerequisite is setup work, not a reason to stop solely because the initial page or data differs. Distinguish unavailable access or capabilities from state the executor can establish.
- Prefer cases that can run independently and repeatedly. Use identifiable test data, record relevant baselines, and describe cleanup or restoration in `steps` after the observations have been captured. Do not add `setup`, `cleanup`, or other fields outside the schema.
- Require an empty environment only when the assertion depends on emptiness. Otherwise, verify the target data and changes relative to the baseline. Do not assume a new tab has isolated storage or that unrelated data may be deleted.
- Shared setup and related case chains are useful when they reduce repeated work. State intentional relationships using existing case IDs in `description` or `preconditions`; do not silently depend on file order or a previous run's data. Explain how to prepare equivalent data when running a case separately.
- Define cleanup ownership: which records were created or changed by the test, and what state should be restored. For destructive or global operations, state the test-data scope needed to preserve unrelated data. Observe results before cleanup; keep cleanup verification distinct from the feature assertions.

## Shared Context and Agent Batches

- Keep common business background, environment, access requirements, and execution capabilities in linked requirement documents rather than repeating full documents in every case. Each case should still name its relevant state, data, actions, and assertions.
- Specify required capabilities according to the scenario: browser interaction, API requests, a local runner, or another available executor. Do not turn every case into a browser case or prescribe a particular tool unless the requirement depends on it.
- Allow the executor to choose order and group compatible setup, actions, and observations. Every case must remain attributable by ID, with independently verifiable expected results; a shared observation does not automatically prove every related case passed.
- When intermediate states matter, make their expected results explicit so evidence can be captured before later actions or cleanup change the state. Never relax a business assertion merely to make a batch pass.
- Generating or reviewing YAML does not itself execute the cases. Keep observed results and execution-source attribution in execution records, not in case definitions.

## Writing Style

- Write like a test engineer, not like a product summary.
- Use concise Chinese unless the requirement or product copy is in English.
- Make `title` action-oriented and specific, usually within 20 Chinese characters when possible.
- Keep each `step` to one business action. Do not describe implementation details such as JavaScript, component internals, or CSS selectors unless the requirement is technical.
- Make each `expected_results` item independently verifiable. Avoid vague results like "works correctly" or "login succeeds" without visible or contractual evidence.
- Put setup data in `preconditions`, not in the first step.
- Use `description` to record why this case matters, especially for risk, edge, compatibility, or inferred behavior.
- Use tags for searchable concepts such as `smoke`, `negative`, `permission`, `boundary`, `async`, `export`, `api`, `ui`, `data-consistency`, or domain terms from the requirement.

## ID Rules

- Use format `TC_<FEATURE_PREFIX>_<NNN>`, for example `TC_LOGIN_001`.
- Use a short uppercase English feature prefix for `{FEATURE_PREFIX}`. Use only uppercase letters, numbers, and underscores.
- Use exactly three digits for the numeric suffix. Pad with leading zeros, such as `001`, `018`, or `120`.
- Keep IDs globally unique across `releases/`.
- When extending an existing file, continue from the highest existing numeric suffix.
- When creating a new file, choose a short feature prefix from the module and feature name.

## Priority Rules

- Use `P0` for core business flows, money/data/security risks, destructive operations, authentication/authorization, or cases that block release.
- Use `P1` for important daily workflows, common negative paths, important validation, and state consistency.
- Use `P2` for rare edge cases, copy/layout details, compatibility checks, and lower-risk exploratory coverage.

## Automation Flag

- Set `auto: true` when the case is stable, deterministic, and can be checked by API, unit, integration, or reliable UI automation.
- Set `auto: false` for visual judgment, complex third-party dependency, one-off exploratory behavior, unstable async timing, or cases that need manual review.
- `auto` describes planned automation suitability, not whether AI has executed or passed the case. A failed or blocked AI attempt does not change the case definition's automation flag by itself.

## Generation Process

1. Read the relevant requirement files in `docs/`.
2. Read the schema and existing release YAML files.
3. Build a short coverage map mentally: happy path, negative path, boundary, permission, state, data consistency, and non-functional risk.
4. Create or update the YAML file under `releases/`.
5. Preserve comments, field order, inline list style, and existing formatting when editing existing YAML.
6. Validate the generated YAML against `schema/test-case-schema.json` when a validator is available.
7. Review the result for duplicate IDs, vague expected results, missing required fields, invalid enum values, and cases that are too broad.
8. Check that setup, data ownership, related cases, observations, and cleanup allow both an independent run and compatible batch execution where applicable.

## Quality Checklist

Before finishing, ensure:

- Every file has `metadata` and `test_cases`.
- Every case has `id`, `title`, `priority`, `type`, `steps`, and `expected_results`.
- No case contains fields outside the schema.
- Every `steps` and `expected_results` list has at least one non-empty item.
- IDs are unique and match `^TC_[A-Z0-9_]{3,}_[0-9]{3}$`.
- Expected results include concrete UI/API/data assertions.
- The generated set covers both expected behavior and meaningful risks.
- The cases are useful in Casebook without needing the original requirement open beside them.
- Preconditions describe achievable setup; existing compatible data does not become an automatic blocker.
- Test-data ownership, cleanup, and any intentional case relationships are clear without relying on a previous execution.
