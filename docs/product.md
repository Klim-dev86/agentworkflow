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

The planned task model contains:

- id: UUID string.
- title: trimmed string, 1 to 200 characters.
- completed: boolean.
- createdAt: ISO timestamp string.

Duplicate titles are allowed.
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

Features are delivered through separate task specifications.
