import { describe, expect, expectTypeOf, it, vi } from 'vitest'
import type { Task } from './task.ts'
import { addTask, removeTask, renameTask, setTaskCompleted } from './task-collection.ts'

const first = Object.freeze({
  id: 'first',
  title: 'Plan  B',
  completed: false,
  createdAt: '2025-01-01T00:00:00.000Z',
})
const middle = Object.freeze({
  id: 'middle',
  title: 'Plan  B',
  completed: true,
  createdAt: '2025-01-02T00:00:00.000Z',
})
const last = Object.freeze({
  id: 'last',
  title: 'Review',
  completed: false,
  createdAt: '2025-01-03T00:00:00.000Z',
})
const tasks: readonly Task[] = Object.freeze([first, middle, last])
const emptyTasks: readonly Task[] = Object.freeze([])
const invalidTitles = ['', ' \t\n ', 'a'.repeat(201), '😀'.repeat(100) + 'a']

it('exports the four readonly collection signatures', () => {
  expectTypeOf(addTask).toEqualTypeOf<(tasks: readonly Task[], title: string) => readonly Task[]>()
  expectTypeOf(renameTask).toEqualTypeOf<
    (tasks: readonly Task[], id: string, title: string) => readonly Task[]
  >()
  expectTypeOf(setTaskCompleted).toEqualTypeOf<
    (tasks: readonly Task[], id: string, completed: boolean) => readonly Task[]
  >()
  expectTypeOf(removeTask).toEqualTypeOf<(tasks: readonly Task[], id: string) => readonly Task[]>()
})

describe('addTask', () => {
  it('prepends an incomplete task with a duplicate title, a fresh UUID v4 and UTC time', () => {
    vi.useFakeTimers()

    try {
      vi.setSystemTime(new Date('2026-01-02T03:04:05.678Z'))

      const result = addTask(tasks, ' \t Plan  B \n')

      expect(result).not.toBe(tasks)
      expect(result).toHaveLength(4)
      expect(result).toEqual([
        {
          id: expect.stringMatching(
            /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
          ),
          title: 'Plan  B',
          completed: false,
          createdAt: '2026-01-02T03:04:05.678Z',
        },
        first,
        middle,
        last,
      ])
      expect(new Set(result.map((task) => task.id)).size).toBe(result.length)
    } finally {
      vi.useRealTimers()
    }
  })

  it('accepts a 200-code-unit normalized title in an empty collection', () => {
    const title = '😀'.repeat(100)
    const result = addTask(emptyTasks, `  ${title}  `)

    expect(result).not.toBe(emptyTasks)
    expect(result).toHaveLength(1)
    expect(result[0]).toMatchObject({ title, completed: false })
  })

  it.each(invalidTitles)('throws RangeError for an invalid title (%#)', (title) => {
    expect(() => addTask(tasks, title)).toThrow(RangeError)
  })
})

describe('renameTask', () => {
  it('normalizes the title and preserves the matching task’s position and metadata', () => {
    const title = 'Check  details\nnext step'
    const result = renameTask(tasks, middle.id, ` \t${title} \n`)

    expect(result).not.toBe(tasks)
    expect(result).toEqual([first, { ...middle, title }, last])
  })

  it('allows a rename to duplicate another task title', () => {
    const result = renameTask(tasks, last.id, first.title)

    expect(result).not.toBe(tasks)
    expect(result).toEqual([first, middle, { ...last, title: first.title }])
  })

  it('returns the original collection when the normalized title matches', () => {
    expect(renameTask(tasks, middle.id, ' \t Plan  B \n')).toBe(tasks)
  })

  it.each(invalidTitles)(
    'throws RangeError for an invalid title on an existing ID (%#)',
    (title) => {
      expect(() => renameTask(tasks, middle.id, title)).toThrow(RangeError)
    },
  )
})

describe('setTaskCompleted', () => {
  it.each([
    { target: first, completed: true, expected: [{ ...first, completed: true }, middle, last] },
    { target: middle, completed: false, expected: [first, { ...middle, completed: false }, last] },
  ])(
    'sets completion to $completed and preserves other fields and order',
    ({ target, completed, expected }) => {
      const result = setTaskCompleted(tasks, target.id, completed)

      expect(result).not.toBe(tasks)
      expect(result).toEqual(expected)
    },
  )

  it('returns the original collection when the requested completion already matches', () => {
    expect(setTaskCompleted(tasks, first.id, false)).toBe(tasks)
    expect(setTaskCompleted(tasks, middle.id, true)).toBe(tasks)
  })
})

describe('removeTask', () => {
  it('removes only the matching ID and preserves the order of the remaining tasks', () => {
    const result = removeTask(tasks, middle.id)

    expect(result).not.toBe(tasks)
    expect(result).toEqual([first, last])
  })
})

describe.each([
  { name: 'a populated collection', collection: tasks },
  { name: 'an empty collection', collection: emptyTasks },
])('unknown IDs in $name', ({ collection }) => {
  it('returns the original collection when renaming with a valid title', () => {
    expect(renameTask(collection, 'missing', 'Other title')).toBe(collection)
  })

  it('returns the original collection when renaming with an invalid title', () => {
    expect(renameTask(collection, 'missing', '  ')).toBe(collection)
  })

  it('returns the original collection when setting completion', () => {
    expect(setTaskCompleted(collection, 'missing', true)).toBe(collection)
  })

  it('returns the original collection when removing', () => {
    expect(removeTask(collection, 'missing')).toBe(collection)
  })
})
