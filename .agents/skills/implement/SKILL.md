---
name: implement
description: Draft minimal implementation for an approved AgentWorkflow change after the runner has verified RED and frozen tests. Use only in the implementation stage.
---

# Implement

- Read the approved target behaviour, current implementation and frozen tests.
- Implement the requirements, not merely the observed assertions. Preserve existing behaviour.
- Prefer simple typed code; do not add dependencies or unrelated abstractions.
- Write complete implementation files only into the assigned staging directory.
- Do not change tests, requirements, configuration or actual project files.
- Do not run verification or permission probes; the runner promotes drafts and verifies GREEN.
- Report draft paths, relevant criteria and unverified behaviour, then stop.
