# Task: 001 - Task Domain Model

## Objective

Establish a framework-independent task model and reusable title validation for subsequent Task Manager features.

## Context

Follow the task model requirements in `docs/product.md` and the execution contract in `docs/agent-contract.md`.

The application currently contains only an engineering baseline shell.

## In Scope

- Define and export the `Task` type in `src/domain/task.ts`.
- Export `normalizeTaskTitle(title: string): string`.
- Export `createTask(title: string): Task`.
- Add behavioural unit tests in `src/domain/task.test.ts`.

Only these two source and test files may be created or modified.

## Out of Scope

- React components and application state.
- Task collection operations, editing and deletion.
- Filtering, sorting and persistence.
- UI and styling changes.
- Dependency, configuration, documentation and tooling changes.
- Changes to this specification or acceptance criteria.

## Acceptance Criteria

- AC-01: `Task` contains `id: string`, `title: string`, `completed: boolean` and `createdAt: string`.
- AC-02: `normalizeTaskTitle` removes leading and trailing whitespace while preserving internal content.
- AC-03: Normalized titles containing 1–200 UTF-16 code units are accepted.
- AC-04: Empty, whitespace-only and normalized titles exceeding 200 UTF-16 code units throw `RangeError`.
- AC-05: `createTask` applies the same title normalization and validation rules.
- AC-06: A newly created task has `completed` set to `false`.
- AC-07: Each task creation generates a UUID v4 using the native runtime API.
- AC-08: `createdAt` represents the creation time as an ISO UTC timestamp.
- AC-09: Duplicate titles are permitted.
- AC-10: The module has no React, DOM or external package dependencies.
- AC-11: All required tests and the sandbox quality gate pass.
- AC-12: No files outside the approved scope are modified.

## Verification

- Test title trimming and preservation of internal content.
- Test empty and whitespace-only titles.
- Test normalized title lengths of 1, 200 and 201.
- Test validation through `createTask`.
- Test task defaults, UUID format and creation time.
- Test duplicate titles.
- Keep tests independent of uncontrolled timing.
- Run focused unit tests.
- Run `pnpm --silent run check:json`.
- Stop for human review and independent acceptance.

## Dependencies

None beyond the existing engineering baseline.
