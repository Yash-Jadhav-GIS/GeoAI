import { expect, test } from '@playwright/test'
import path from 'node:path'

test('upload, query, and remove a real layer', async ({ page, request }) => {
  test.setTimeout(120_000)
  const sessionId = `pw-react-${Date.now()}`
  await page.goto(`/?sid=${sessionId}`)

  await expect(page.getByText('API ok')).toBeVisible({ timeout: 30_000 })

  const fixture = path.join(process.cwd(), 'tests', 'e2e', 'schools.geojson')

  await page.getByTestId('layer-file').setInputFiles(fixture)
  await expect(page.getByRole('heading', { name: 'Review upload' })).toBeVisible()
  await page.getByTestId('confirm-upload').click()

  await expect(page.getByTestId('layer-select')).not.toHaveValue('')
  await expect(page.getByLabel('Layer map')).toBeVisible()
  await page.getByTestId('query-input').fill('show all schools')
  const queryResponse = page.waitForResponse(
    (response) => response.url().includes('/geoagent/v1/layers/') &&
      response.request().method() === 'POST',
    { timeout: 30_000 },
  )
  await page.getByTestId('query-submit').click()
  const response = await queryResponse
  expect(response.status()).toBe(200)

  await expect(page.getByText(/Request ID:/)).toBeVisible({ timeout: 60_000 })
  await expect(page.getByText(/Pune School|No summary returned/)).toBeVisible()
  await expect(page.getByLabel('Layer map')).toBeVisible()

  await page.getByTestId('remove-layer').click()
  await page.getByRole('button', { name: 'Remove layer', exact: true }).click()

  await expect(page.getByTestId('layer-select')).toHaveValue('')

  const layers = await request.get('http://127.0.0.1:8001/geoagent/v1/layers', {
    headers: { 'X-Session-Id': sessionId, 'X-UI': 'react' },
  })
  expect(layers.ok()).toBeTruthy()
  expect(await layers.json()).toMatchObject({ layers: [] })
})

test('cancelled prepare leaves no layer', async ({ page }) => {
  const sessionId = `pw-cancel-${Date.now()}`
  await page.goto(`/?sid=${sessionId}`)
  await expect(page.getByText('API ok')).toBeVisible({ timeout: 30_000 })

  const fixture = path.join(process.cwd(), 'tests', 'e2e', 'schools.geojson')
  await page.getByTestId('layer-file').setInputFiles(fixture)
  await expect(page.getByRole('heading', { name: 'Review upload' })).toBeVisible()
  await page.getByTestId('cancel-upload').click()

  await expect(page.getByTestId('layer-select')).toHaveValue('')
})

test('query response exposes a resolvable request trace', async ({ request }) => {
  const sessionId = `pw-trace-${Date.now()}`
  const query = await request.post('http://127.0.0.1:8001/geoagent/v1/query', {
    headers: {
      'Content-Type': 'application/json',
      'X-Session-Id': sessionId,
      'X-UI': 'react',
    },
    data: { query: '/help' },
  })

  expect(query.ok()).toBeTruthy()
  const body = await query.json()
  expect(body.request_id).toBeTruthy()

  const trace = await request.get(
    `http://127.0.0.1:8001/geoagent/v1/requests/${body.request_id}`,
    {
      headers: {
        'X-Session-Id': sessionId,
        'X-UI': 'react',
      },
    },
  )
  expect(trace.ok()).toBeTruthy()
  expect(await trace.json()).toMatchObject({ request_id: body.request_id })
})

test('isolated query limiter returns 429', async ({ request }) => {
  const headers = {
    'Content-Type': 'application/json',
    'X-Session-Id': `pw-limit-${Date.now()}`,
    'X-UI': 'react',
  }

  await request.post('http://127.0.0.1:8011/geoagent/v1/query', {
    headers,
    data: { query: '/help' },
  })
  await request.post('http://127.0.0.1:8011/geoagent/v1/query', {
    headers,
    data: { query: '/help' },
  })
  const limited = await request.post('http://127.0.0.1:8011/geoagent/v1/query', {
    headers,
    data: { query: '/help' },
  })

  expect(limited.status()).toBe(429)
})
