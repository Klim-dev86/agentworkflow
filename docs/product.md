# Product Specification

## Purpose

Task Manager is a minimal reference application for evaluating
agent-first frontend development workflows.

## MVP

Users can:

- Create tasks.
- Edit task titles.
- Mark tasks as completed or active.
- Delete tasks.
- Filter tasks by all, active or completed.
- See the active task count.
- Retain tasks across page reloads.

## Task Model

The implemented task model and title validation are defined in
[Task Domain Model](../specs/domain/task.md).
Tasks are displayed newest first.

## User Experience

- English-language interface.
- Accessible semantic HTML.
- Keyboard-operable controls.
- Clear validation and empty states.
- Responsive layout supporting widths from 320 pixels.

## Persistence

Use browser localStorage.

No backend, database, authentication or external API is required.

## Out of Scope

- Collaboration and user accounts.
- Cloud synchronization.
- Task priorities, tags and due dates.
- Notifications.
- Deployment infrastructure.

## Current Status

The engineering baseline and task domain model are implemented.

Task creation and title validation are available as domain functions.
The UI remains an application shell.
Collection operations, filtering and persistence are not yet implemented.

Implemented behaviour is recorded in living specifications.
Changes are proposed and approved separately.
