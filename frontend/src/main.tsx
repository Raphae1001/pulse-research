import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import App from './App.tsx'
import { AuthProvider } from './AuthContext.tsx'
import DemoApp from './demo/DemoApp.tsx'
import './index.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        {/* `make demo` builds with VITE_DEMO=true: five screens on replayed data. */}
        {import.meta.env.VITE_DEMO === 'true' ? <DemoApp /> : <App />}
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)
