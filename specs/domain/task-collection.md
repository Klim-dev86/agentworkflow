# Task collection

The collection is an ordered, readonly sequence of tasks with unique IDs. Titles may repeat. The public Task type and title rules are defined in [Task](task.md).

## Public API

```text
addTask(tasks: readonly Task[], title: string): readonly Task[]
renameTask(tasks: readonly Task[], id: string, title: string): readonly Task[]
setTaskCompleted(tasks: readonly Task[], id: string, completed: boolean): readonly Task[]
removeTask(tasks: readonly Task[], id: string): readonly Task[]
```

All operations leave the input array and its task objects unchanged. Changed operations return a new array.

- Add: create a task using `createTask`; prepend it without changing existing tasks. Duplicate titles are allowed.
- Rename: for an existing ID, normalize the title using `normalizeTaskTitle`; replace only the title of that task. Preserve ID, completion, creation time and ordering. If the normalized title equals the current title, return the original array.
- Set completion: replace only the matching task's completion flag with the requested value. Preserve all other fields and ordering. If the flag already matches, return the original array.
- Remove: remove only the matching task; preserve the order of the remaining tasks.

Rename, set completion and remove return the original array for an unknown ID, including an empty collection. Unknown-ID rename does not validate the title. Add and existing-ID rename throw `RangeError` for invalid titles according to the Task contract. No operation mutates inputs, even when it throws.
