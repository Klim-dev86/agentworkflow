---
name: write-tests
description: Write behavioural test drafts for an approved AgentWorkflow change before implementation. Use only in the runner-assigned tests stage.
---

# Write tests

- Read the approved change and relevant current public interfaces and tests.
- Test observable behaviour, acceptance criteria, boundaries and regressions.
- Use real public functions or components; do not mock away the behaviour under test.
- Use deterministic fixtures and stable, distinct test names. Do not skip tests or use only-mode.
- Write complete test files into the assigned staging directory, using final-tree imports.
- Do not implement behaviour or edit the actual project, requirements, existing out-of-scope tests or configuration.
- Do not run tests or permission probes. The runner promotes drafts and verifies RED.
- Report draft paths, covered criteria and any missing coverage, then stop.
