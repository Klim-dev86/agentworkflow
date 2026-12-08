# Plan

1. Runner prepares the approved typed stub. It returns the input unchanged; it is not an implementation.
2. Write deterministic behavioural tests using independent Task fixtures. Test each operation directly; assert required lengths or existence before reading results. Avoid relying on another unfinished operation, so RED fails through assertions rather than runtime exceptions.
3. After verified RED, implement the contract in `spec.patch`. Reuse `createTask` and `normalizeTaskTitle` from `./task.ts` (explicit extension for the independent Node evaluator). Use final-tree imports in test drafts.
4. Keep the existing project formatting conventions (single quotes, no semicolons, trailing commas, 100-column width). Runner owns promotion, verification and any authorized retry.
