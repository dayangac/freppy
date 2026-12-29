import '@fontsource-variable/hanken-grotesk/wght.css'
import '@fontsource-variable/hanken-grotesk/wght-italic.css'
import '@fontsource-variable/stix-two-text/wght.css'
import '@fontsource/commit-mono/400.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { initApi } from './api'
import { App } from './App'
import { applyLook } from './lib/prefs'
import './style.css'

applyLook()
await initApi()
createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
