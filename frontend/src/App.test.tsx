import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import App from './App'

vi.mock('./AuthContext', () => ({
  useAuth: () => ({ user: null, loading: false, login: vi.fn(), logout: vi.fn() }),
}))

describe('App auth gate', () => {
  it('redirects an unauthenticated visitor to the login page', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <App />
      </MemoryRouter>,
    )
    expect(screen.getByLabelText(/mot de passe/i)).toBeInTheDocument()
  })

  it('redirects away from a protected route too', () => {
    render(
      <MemoryRouter initialEntries={['/journal']}>
        <App />
      </MemoryRouter>,
    )
    expect(screen.getByLabelText(/mot de passe/i)).toBeInTheDocument()
  })
})
