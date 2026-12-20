import '@testing-library/jest-dom/vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.jsx'

function renderApp() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

describe('GeoAgent React UI', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders API status and switches the active layer mode', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      if (String(url).endsWith('/health')) {
        return new Response(JSON.stringify({ status: 'ok' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (String(url).endsWith('/geoagent/v1/layers')) {
        return new Response(JSON.stringify({
          layers: [{ layer_id: 'layer-1', filename: 'schools.geojson' }],
        }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (String(url).includes('/geoagent/v1/layers/layer-1/stats')) {
        return new Response(JSON.stringify({
          feature_count: 12,
          crs: 'EPSG:4326',
        }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      throw new Error(`Unexpected request: ${url}`)
    }))

    renderApp()

    await waitFor(() => expect(screen.getByText(/API ok/i)).toBeInTheDocument())
    fireEvent.change(screen.getByLabelText('Active layer'), {
      target: { value: 'layer-1' },
    })

    expect(screen.getByText('Ask about the active layer')).toBeInTheDocument()
  })
})
