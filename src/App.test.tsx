// @vitest-environment jsdom

import './test/setup'
import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import App from './App'

describe('App', () => {
  it('renders the application heading within the main landmark', () => {
    render(<App />)

    const main = screen.getByRole('main')

    expect(
      within(main).getByRole('heading', {
        level: 1,
        name: 'Task Manager',
      }),
    ).toBeInTheDocument()
  })

  it('displays the engineering baseline status', () => {
    render(<App />)

    const main = screen.getByRole('main')

    expect(within(main).getByText('Engineering baseline ready.')).toBeInTheDocument()
  })
})
