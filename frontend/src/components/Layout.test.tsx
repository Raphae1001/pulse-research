import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import Layout from './Layout'

// The "PAPER -- non valide" banner must stay visible everywhere until a
// strategy passes the acceptance gate (Porte A). Layout is the one place that
// banner is rendered, wrapping every authenticated route -- so this
// is the single test that actually proves the requirement, not an
// implementation detail of one page.
vi.mock('../AuthContext', () => ({
  useAuth: () => ({ user: { username: 'test' }, loading: false, logout: vi.fn() }),
}))

describe('Layout', () => {
  it('always shows the PAPER -- non valide banner', () => {
    render(
      <MemoryRouter>
        <Layout />
      </MemoryRouter>,
    )
    expect(screen.getByText(/PAPER -- non valide/i)).toBeInTheDocument()
  })

  it('shows the logged-in username', () => {
    render(
      <MemoryRouter>
        <Layout />
      </MemoryRouter>,
    )
    expect(screen.getByText('test')).toBeInTheDocument()
  })
})
