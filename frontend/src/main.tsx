import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import SharePage from './SharePage.tsx'

const share = window.location.pathname.match(/^\/share\/([\w-]+)\/?$/)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {share ? <SharePage token={share[1]} /> : <App />}
  </StrictMode>,
)
