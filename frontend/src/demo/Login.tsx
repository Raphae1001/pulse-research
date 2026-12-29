import { useState } from 'react'
import { useAuth } from '../AuthContext'
import { fetchLoginHint } from './api'

export default function Login() {
  const { login } = useAuth()
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function signIn() {
    setBusy(true)
    setError(null)
    try {
      const hint = await fetchLoginHint()
      await login(hint.username, hint.password, hint.totp_code)
    } catch {
      setError('Sign-in failed. Is the demo API running?')
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto mt-24 max-w-sm space-y-4 rounded-xl border border-slate-800 bg-slate-900 p-6 text-center">
      <h1 className="text-xl font-semibold text-slate-100">PULSE demo</h1>
      <p className="text-sm text-slate-400">
        The live system asks for a password and a one-time code. This demo signs in through the same
        login with throwaway credentials.
      </p>
      <button
        onClick={() => void signIn()}
        disabled={busy}
        className="w-full rounded-md bg-cyan-600 px-3 py-2 font-medium text-white hover:bg-cyan-500 disabled:opacity-50"
      >
        Use demo login
      </button>
      {error && <p className="text-sm text-red-400">{error}</p>}
    </div>
  )
}
