# Casebook Agent Instructions

## Test Case Generation

When generating, extending, reviewing, or validating Casebook YAML test cases, read and follow:

`./.agents/skills/casebook-test-cases/SKILL.md`

Use that skill as the source of truth for how to understand requirements, design test scenarios, write cases like a tester, and produce YAML files that work with Casebook.

## Project Inputs

- Read requirements and product notes from `docs/`.
- Read schema constraints from `schema/test-case-schema.json`.
- Inspect existing test cases under `releases/` before creating or updating YAML.
- When available, use `.casebook/ai.yaml` to locate linked requirements and configured execution targets. Keep machine-specific settings in `.casebook/ai-local.yaml`.

## Case Design and Execution

Follow the test-case skill for detailed design guidance, including data preparation, cleanup, and batch compatibility.

- Keep cases focused and independently repeatable. State required data, a reproducible preparation method, and how test-owned data or changed state should be cleaned up or restored.
- Make intentional case relationships explicit by ID; do not silently depend on file order or data left by another execution.
- Keep shared background and environment details in linked requirement documents. Allow the Agent to group compatible checks while reporting each case and assertion separately.
- Treat preconditions as setup work. An initial state that differs from the description is not itself a blocker; prepare the required state within the authorized scope and preserve unrelated data.
- Choose execution tools according to the scenario and available capabilities. Cases may require a browser, API, local runner, or another executor.
- Writing or reviewing cases does not execute them. Record actual observations and execution-source attribution in execution records, and keep the YAML `auto` flag separate from AI execution results.

## Output Rules

- Write real test cases under `releases/`.
- Keep `releases/example/` for scaffold examples only.
- Do not invent YAML fields outside `schema/test-case-schema.json`.
- Preserve existing case IDs unless the user explicitly asks to rename or delete them.

## Local Review

Use `casebook serve releases` to browse, review, mark, and edit generated cases locally.
