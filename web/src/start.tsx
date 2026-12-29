import { StrictMode, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import './fonts.css'
import './styles/app.css'

/** Puts a page on the screen, in place of the empty one. */
export function show(page: ReactNode) {
  const root = document.getElementById('root')
  if (root) createRoot(root).render(<StrictMode>{page}</StrictMode>)
}
