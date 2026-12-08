import { createTask, normalizeTaskTitle } from './task.ts'
import type { Task } from './task.ts'

export function addTask(tasks: readonly Task[], title: string): readonly Task[] {
  return [createTask(title), ...tasks]
}

export function renameTask(tasks: readonly Task[], id: string, title: string): readonly Task[] {
  const task = tasks.find((task) => task.id === id)
  if (!task) {
    return tasks
  }

  const normalizedTitle = normalizeTaskTitle(title)
  if (task.title === normalizedTitle) {
    return tasks
  }

  return tasks.map((item) => (item === task ? { ...task, title: normalizedTitle } : item))
}

export function setTaskCompleted(
  tasks: readonly Task[],
  id: string,
  completed: boolean,
): readonly Task[] {
  const task = tasks.find((task) => task.id === id)
  if (!task || task.completed === completed) {
    return tasks
  }

  return tasks.map((item) => (item === task ? { ...task, completed } : item))
}

export function removeTask(tasks: readonly Task[], id: string): readonly Task[] {
  const index = tasks.findIndex((task) => task.id === id)
  if (index === -1) {
    return tasks
  }

  return [...tasks.slice(0, index), ...tasks.slice(index + 1)]
}
