import { describe, expect, it, vi } from 'vitest'
import { createTask, normalizeTaskTitle } from './task'

describe('normalizeTaskTitle', () => {
  it('trims surrounding whitespace and preserves internal content', () => {
    expect(normalizeTaskTitle(' \t Plan  B\nnext\tstep \n')).toBe('Plan  B\nnext\tstep')
  })

  it.each(['a', 'a'.repeat(200), '😀'.repeat(100)])('accepts a valid title (%#)', (title) => {
    expect(normalizeTaskTitle(`  ${title}  `)).toBe(title)
  })

  it.each(['', ' \t\n ', 'a'.repeat(201), '😀'.repeat(100) + 'a'])(
    'rejects an invalid title (%#)',
    (title) => {
      expect(() => normalizeTaskTitle(title)).toThrow(RangeError)
      expect(() => createTask(title)).toThrow(RangeError)
    },
  )
})

describe('createTask', () => {
  it('sets the normalized title, defaults, UUID v4 and UTC creation time', () => {
    vi.useFakeTimers()

    try {
      vi.setSystemTime(new Date('2026-01-02T03:04:05.678Z'))

      expect(createTask('  Plan  B  ')).toEqual({
        id: expect.stringMatching(
          /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
        ),
        title: 'Plan  B',
        completed: false,
        createdAt: '2026-01-02T03:04:05.678Z',
      })
    } finally {
      vi.useRealTimers()
    }
  })

  it('allows duplicate titles and generates a distinct ID for each task', () => {
    const first = createTask('Plan B')
    const second = createTask('Plan B')

    expect(first.title).toBe(second.title)
    expect(first.id).not.toBe(second.id)
  })
})
