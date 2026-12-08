export type Task = {
  id: string
  title: string
  completed: boolean
  createdAt: string
}

export function normalizeTaskTitle(title: string): string {
  const normalizedTitle = title.trim()

  if (normalizedTitle.length < 1 || normalizedTitle.length > 200) {
    throw new RangeError('Task title must contain 1 to 200 UTF-16 code units after trimming.')
  }

  return normalizedTitle
}

export function createTask(title: string): Task {
  const normalizedTitle = normalizeTaskTitle(title)

  return {
    id: globalThis.crypto.randomUUID(),
    title: normalizedTitle,
    completed: false,
    createdAt: new Date().toISOString(),
  }
}
