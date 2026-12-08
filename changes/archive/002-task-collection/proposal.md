# TASK-002 — Immutable task collection

Add a non-mutating domain module for adding, renaming, completing/reactivating and removing tasks. Reuse the existing Task type, creation and title validation from TASK-001. Keep ordering and existing task metadata intact.

Scope: `src/domain/task-collection.ts` and `src/domain/task-collection.test.ts` only. No UI, storage, filtering, dependencies or changes to TASK-001. The proposed living specification is in `spec.patch`.
