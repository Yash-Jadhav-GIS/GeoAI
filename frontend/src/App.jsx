import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

const API = import.meta.env.VITE_API_URL || ''
const SESSION_ID = new URLSearchParams(window.location.search).get('sid')
  || 'web-' + Math.random().toString(36).slice(2, 10)

const EXAMPLES = [
  'top 10 wards by population in Pune',
  'buffer 2km around Dadar station',
  '/stats districts in Maharashtra',
]

const TILE_LABELS = {
  'OpenStreetMap': 'OpenStreetMap',
  'CartoDB.Positron': 'CartoDB Positron',
  'CartoDB.DarkMatter': 'CartoDB Dark Matter',
  'Esri.WorldImagery': 'Esri Satellite',
  'OpenTopoMap': 'OpenTopoMap',
}

const TILE_URLS = {
  'OpenStreetMap': 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
  'CartoDB.Positron': 'https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png',
  'CartoDB.DarkMatter': 'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png',
  'Esri.WorldImagery': 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
  'OpenTopoMap': 'https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png',
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {})
  headers.set('X-Session-Id', SESSION_ID)
  headers.set('X-UI', 'react')
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const response = await fetch(`${API}${path}`, { ...options, headers })
  const contentType = response.headers.get('content-type') || ''
  const body = contentType.includes('application/json') ? await response.json() : await response.text()
  if (!response.ok) {
    const detail = typeof body === 'object' ? body.error?.message || body.detail : body
    throw new Error(detail || `HTTP ${response.status}`)
  }
  return body
}

function applyBasemap(html, scheme) {
  if (!html || !scheme) return html
  const url = TILE_URLS[scheme]
  return html.replace(/(L\.tileLayer\(\s*['"])([^'"]+)(['"])/, `$1${url}$3`)
}

export default function App() {
  const queryClient = useQueryClient()
  const abortRef = useRef(null)
  const fileRef = useRef(null)
  const [health, setHealth] = useState('checking')
  const [query, setQuery] = useState('')
  const [result, setResult] = useState(null)
  const [basemap, setBasemap] = useState('OpenStreetMap')
  const [view, setView] = useState('split')
  const [fullscreen, setFullscreen] = useState(false)
  const [selectedLayer, setSelectedLayer] = useState('')
  const [uploadReview, setUploadReview] = useState(null)
  const [removeLayer, setRemoveLayer] = useState(null)
  const [error, setError] = useState('')

  const layersQuery = useQuery({
    queryKey: ['layers'],
    queryFn: () => apiFetch('/geoagent/v1/layers'),
  })

  const layers = layersQuery.data?.layers || []

  useEffect(() => {
    apiFetch('/health')
      .then((data) => setHealth(data.status || 'ok'))
      .catch(() => setHealth('offline'))
  }, [])

  useEffect(() => {
    if (!fullscreen) return
    const onKey = (event) => {
      if (event.key === 'Escape') setFullscreen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [fullscreen])

  const prepareMutation = useMutation({
    mutationFn: async (file) => {
      const form = new FormData()
      form.append('file', file)
      return apiFetch('/geoagent/v1/layers/uploads/prepare', { method: 'POST', body: form })
    },
    onSuccess: (review) => setUploadReview(review),
  })

  const commitMutation = useMutation({
    mutationFn: (uploadId) => apiFetch(
      `/geoagent/v1/layers/uploads/${uploadId}/commit`,
      { method: 'POST', body: {} },
    ),
    onSuccess: (committed) => {
      setUploadReview(null)
      setSelectedLayer(committed.layer_id)
      queryClient.invalidateQueries({ queryKey: ['layers'] })
    },
  })

  const cancelMutation = useMutation({
    mutationFn: (uploadId) => apiFetch(
      `/geoagent/v1/layers/uploads/${uploadId}`,
      { method: 'DELETE' },
    ),
    onSuccess: () => setUploadReview(null),
  })

  const removeMutation = useMutation({
    mutationFn: (layerId) => apiFetch(
      `/geoagent/v1/layers/${layerId}`,
      { method: 'DELETE' },
    ),
    onSuccess: (_data, layerId) => {
      if (selectedLayer === layerId) setSelectedLayer('')
      setRemoveLayer(null)
      queryClient.invalidateQueries({ queryKey: ['layers'] })
    },
  })

  const queryMutation = useMutation({
    mutationFn: async ({ text, signal }) => {
      abortRef.current = signal
      const path = selectedLayer
        ? `/geoagent/v1/layers/${selectedLayer}/query`
        : '/geoagent/v1/query'
      return apiFetch(path, {
        method: 'POST',
        body: JSON.stringify({ query: text, tiles: basemap }),
        signal,
      })
    },
    onMutate: () => {
      setError('')
      setFullscreen(false)
    },
    onSuccess: (data) => setResult(data),
    onError: (err) => {
      if (err.name !== 'AbortError') setError(err.message || 'Request failed')
    },
  })

  const metadataQuery = useQuery({
    queryKey: ['layer', selectedLayer],
    queryFn: () => apiFetch(`/geoagent/v1/layers/${selectedLayer}/stats`),
    enabled: Boolean(selectedLayer),
  })

  function submit(event) {
    event.preventDefault()
    const text = query.trim()
    if (!text || queryMutation.isPending) return
    const controller = new AbortController()
    abortRef.current = controller
    queryMutation.mutate({ text, signal: controller.signal })
  }

  function cancelQuery() {
    abortRef.current?.abort()
  }

  function onFileChange(event) {
    const file = event.target.files?.[0]
    if (file) prepareMutation.mutate(file)
  }

  const columns = result?.table?.length
    ? Object.keys(result.table[0]).filter((key) => key !== 'geometry')
    : []

  const mapDoc = useMemo(
    () => applyBasemap(result?.map_html, basemap),
    [result?.map_html, basemap],
  )

  function mapBlobUrl() {
    return URL.createObjectURL(new Blob([mapDoc], { type: 'text/html' }))
  }

  function openMap() {
    window.open(mapBlobUrl(), '_blank', 'noopener,noreferrer')
  }

  function downloadMap() {
    const link = document.createElement('a')
    const url = mapBlobUrl()
    link.href = url
    link.download = 'geoagent-map.html'
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  async function runExport(command) {
    const text = command
    const controller = new AbortController()
    abortRef.current = controller
    queryMutation.mutate({ text, signal: controller.signal })
  }

  async function downloadArtifact() {
    const match = result?.summary?.match(/GET (\/geoagent\/v1\/artifact\/[^`\s]+)/)
    if (!match) return
    const response = await fetch(`${API}${match[1]}`, {
      headers: { 'X-Session-Id': SESSION_ID, 'X-UI': 'react' },
    })
    if (!response.ok) throw new Error(`Artifact download failed: HTTP ${response.status}`)
    const blob = await response.blob()
    const disposition = response.headers.get('content-disposition') || ''
    const filenameMatch = disposition.match(/filename="?([^";]+)"?/i)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filenameMatch?.[1] || 'geoagent-export'
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return (
    <div className="app">
      <header>
        <div className="brand">
          <span className="mark">◈</span>
          <div><h1>GeoAgent</h1><p>Natural-language geospatial assistant</p></div>
        </div>
        <span className={`status ${health}`}><span className="dot" /> API {health}</span>
      </header>

      <main>
        <section className="workspace-bar">
          <div>
            <label htmlFor="layer-select">Active layer</label>
            <select
              id="layer-select"
              data-testid="layer-select"
              value={selectedLayer}
              onChange={(event) => setSelectedLayer(event.target.value)}
            >
              <option value="">No layer — place query</option>
              {layers.map((layer) => (
                <option key={layer.layer_id} value={layer.layer_id}>
                  {layer.filename}
                </option>
              ))}
            </select>
          </div>
          <div className="workspace-actions">
            <input ref={fileRef} data-testid="layer-file" className="hidden-file" type="file" accept=".csv,.geojson,.json,.gpkg,.zip" onChange={onFileChange} />
            <button type="button" className="secondary" data-testid="upload-layer" onClick={() => fileRef.current?.click()} disabled={prepareMutation.isPending}>
              {prepareMutation.isPending ? 'Preparing…' : 'Upload layer'}
            </button>
            {selectedLayer && (
              <button type="button" className="danger" data-testid="remove-layer" onClick={() => setRemoveLayer(layers.find((layer) => layer.layer_id === selectedLayer) || { layer_id: selectedLayer })}>
                Remove
              </button>
            )}
          </div>
        </section>

        {selectedLayer && metadataQuery.data && (
          <aside className="layer-summary" aria-label="Layer summary">
            <strong>{layers.find((layer) => layer.layer_id === selectedLayer)?.filename || 'Active layer'}</strong>
            <span>{metadataQuery.data.feature_count} features</span>
            <span>{metadataQuery.data.crs || 'Unknown CRS'}</span>
          </aside>
        )}

        <form onSubmit={submit} className="query-card">
          <label htmlFor="q">{selectedLayer ? 'Ask about the active layer' : 'Ask a spatial question'}</label>
          <div className="input-row">
            <input id="q" data-testid="query-input" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="e.g. show me schools within 2km of Andheri station" maxLength={500} />
            {queryMutation.isPending ? (
              <button type="button" className="cancel" onClick={cancelQuery}>Cancel</button>
            ) : (
              <button type="submit" data-testid="query-submit" disabled={!query.trim()}>Ask</button>
            )}
          </div>
          <div className="examples">
            {EXAMPLES.map((example) => (
              <button type="button" key={example} className="chip" onClick={() => setQuery(example)}>{example}</button>
            ))}
          </div>
        </form>

        {(error || prepareMutation.error || commitMutation.error || cancelMutation.error || removeMutation.error) && (
          <div className="error" role="alert">
            {error || prepareMutation.error?.message || commitMutation.error?.message || cancelMutation.error?.message || removeMutation.error?.message}
          </div>
        )}

        {result && (
          <section className="results">
            <div className="panel summary-panel">
              <h2>Summary</h2>
              <p>{result.summary || 'No summary returned.'}</p>
              {result.errors?.length > 0 && <ul className="errors">{result.errors.map((item, index) => <li key={index}>{item}</li>)}</ul>}
              {result.request_id && <small className="muted">Request ID: {result.request_id}</small>}
            </div>

            {(result.map_html || columns.length > 0) && (
              <>
                <div className="results-toolbar">
                  <div className="segmented" aria-label="Result view">
                    <button type="button" className={view === 'split' ? 'active' : ''} onClick={() => setView('split')}>Split</button>
                    <button type="button" className={view === 'map' ? 'active' : ''} onClick={() => setView('map')} disabled={!result.map_html}>Map</button>
                    <button type="button" className={view === 'table' ? 'active' : ''} onClick={() => setView('table')} disabled={!columns.length}>Table</button>
                  </div>
                  <div className="map-tools">
                    <label className="basemap-picker">Basemap
                      <select value={basemap} onChange={(event) => setBasemap(event.target.value)}>
                        {Object.entries(TILE_LABELS).map(([scheme, label]) => <option key={scheme} value={scheme}>{label}</option>)}
                      </select>
                    </label>
                    <button type="button" className="tool" onClick={openMap} disabled={!result.map_html}>↗ New tab</button>
                    <button type="button" className="tool" onClick={downloadMap} disabled={!result.map_html}>⬇ Download</button>
                    <button type="button" className="tool" onClick={() => runExport('/export geojson')}>Export GeoJSON</button>
                    <button type="button" className="tool" onClick={() => runExport('/generate-pdf')}>Generate PDF</button>
                    {/GET \/geoagent\/v1\/artifact\//.test(result.summary || '') && (
                      <button type="button" className="tool" onClick={downloadArtifact}>Download artifact</button>
                    )}
                    <button type="button" className="tool" onClick={() => setFullscreen((value) => !value)} disabled={!result.map_html}>{fullscreen ? '✕ Exit' : '⛶ Fullscreen'}</button>
                  </div>
                </div>

                <div className={`results-grid ${view}`}>
                  {result.map_html && view !== 'table' && (
                    <div className={`panel map-panel ${fullscreen ? 'fullscreen' : ''}`}>
                      <h2>Map <span className="basemap-name">· {TILE_LABELS[basemap]}</span></h2>
                      <iframe key={basemap} title="Result map" srcDoc={mapDoc} />
                    </div>
                  )}
                  {columns.length > 0 && view !== 'map' && (
                    <div className="panel table-panel">
                      <h2>Results ({result.table.length})</h2>
                      <div className="table-scroll">
                        <table>
                          <thead><tr>{columns.map((column) => <th key={column}>{column}</th>)}</tr></thead>
                          <tbody>{result.table.slice(0, 100).map((row, index) => (
                            <tr key={index}>{columns.map((column) => <td key={column}>{String(row[column] ?? '')}</td>)}</tr>
                          ))}</tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              </>
            )}
          </section>
        )}
      </main>

      {uploadReview && (
        <div className="modal-backdrop" role="presentation">
          <section className="modal" role="dialog" aria-modal="true" aria-labelledby="upload-title">
            <h2 id="upload-title">Review upload</h2>
            <p><strong>{uploadReview.summary?.feature_count ?? 0}</strong> features found.</p>
            {uploadReview.warnings?.length > 0 && (
              <ul>{uploadReview.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
            )}
            <div className="modal-actions">
              <button type="button" className="danger" data-testid="cancel-upload" onClick={() => cancelMutation.mutate(uploadReview.upload_id)}>Cancel</button>
              <button type="button" data-testid="confirm-upload" onClick={() => commitMutation.mutate(uploadReview.upload_id)}>Confirm upload</button>
            </div>
          </section>
        </div>
      )}

      {removeLayer && (
        <div className="modal-backdrop" role="presentation">
          <section className="modal" role="dialog" aria-modal="true" aria-labelledby="remove-title">
            <h2 id="remove-title">Remove layer?</h2>
            <p>This removes <strong>{removeLayer.filename || removeLayer.layer_id}</strong>. Query history is preserved.</p>
            <div className="modal-actions">
              <button type="button" className="danger" onClick={() => setRemoveLayer(null)}>Keep layer</button>
              <button type="button" onClick={() => removeMutation.mutate(removeLayer.layer_id)}>Remove layer</button>
            </div>
          </section>
        </div>
      )}
    </div>
  )
}
