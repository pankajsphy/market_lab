import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './styles/tokens.css'
import './styles/components.css'
import App from './App.tsx'
import { applyTheme } from './useTheme'

// Before the first render, so an explicit theme choice is in place on the
// very first paint rather than flashing the system theme and then switching.
applyTheme()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
