# Task Domain Model

## Public Contract

The framework-independent module `src/domain/task.ts` exports:

- `Task`
- `normalizeTaskTitle(title: string): string`
- `createTask(title: string): Task`

A `Task` contains:

- `id: string`
- `title: string`
- `completed: boolean`
- `createdAt: string`

## Title Validation

- Remove leading and trailing whitespace.
- Preserve internal content, including internal whitespace.
- Accept normalized titles containing 1–200 UTF-16 code units.
- Throw `RangeError` for normalized titles outside this range.

## Task Creation

- Apply the same title normalization and validation rules.
- Generate a UUID v4 using the native runtime API.
- Set `completed` to `false`.
- Record the creation time as an ISO UTC timestamp.
- Allow duplicate titles.

## Constraints

The module must not depend on React, the DOM or external packages.
