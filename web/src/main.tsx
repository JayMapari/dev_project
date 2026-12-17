import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import '@fontsource-variable/inter'
import '@fontsource-variable/manrope'
import './index.css'
import App from './App'

const client = new QueryClient({
  defaultOptions: { queries: { retry: 1, staleTime: 1000, gcTime: 120000 } },
})
createRoot(document.getElementById('root')!).render(
  <StrictMode><QueryClientProvider client={client}><App /></QueryClientProvider></StrictMode>
)
