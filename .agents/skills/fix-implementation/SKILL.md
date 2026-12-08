---
name: fix-implementation
description: Correct an implementation draft after a runner-approved retry of a failed GREEN gate. Use only in an authorized implementation retry.
---

# Fix implementation

- Read the runner-provided failure diagnostics, approved target behaviour and frozen tests.
- If diagnostics are missing or indicate an infrastructure or scope problem, report a blocker and stop.
- Identify the behaviour mismatch and make the smallest justified correction.
- Preserve passing behaviour and all frozen tests; never weaken assertions.
- Write complete corrected implementation files only into the assigned staging directory.
- Do not run verification, permission probes or protected operations.
- Report the correction and unverified behaviour, then stop.
