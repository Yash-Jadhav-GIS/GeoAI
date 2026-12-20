import { expect, test } from '@playwright/test'
import path from 'node:path'

test('Streamlit API upload, query, and remove journey', async ({ page, request }) => {
  test.setTimeout(120_000)
  const sessionId = `pw-streamlit-${Date.now()}`
  await page.goto(`http://127.0.0.1:8501/?sid=${sessionId}`)
  await page.locator('input[type=file]').waitFor({ state: 'attached', timeout: 30_000 })

  const fixture = path.join(process.cwd(), 'tests', 'e2e', 'schools.geojson')
  await page.locator('input[type=file]').setInputFiles(fixture)
  await expect(page.getByText(/Review upload:/)).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: 'Confirm upload' }).click()
  await expect(page.getByRole('button', { name: /Remove uploaded layer/ })).toBeVisible({ timeout: 30_000 })
  await expect(page.frameLocator('iframe').locator('.leaflet-interactive')).toBeVisible()

  const queryInput = page.getByPlaceholder(/show hospitals/i)
  await queryInput.fill('top 1 by capacity')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText(/Matching features/)).toBeVisible({ timeout: 60_000 })
  await expect(page.locator('iframe')).not.toHaveCount(0)

  await page.getByRole('button', { name: /Remove uploaded layer/ }).click()

  await expect.poll(async () => {
    const layers = await request.get('http://127.0.0.1:8001/geoagent/v1/layers', {
      headers: { 'X-Session-Id': sessionId, 'X-UI': 'streamlit' },
    })
    return layers.ok() ? (await layers.json()).layers.length : -1
  }, { timeout: 30_000 }).toBe(0)
})

test('Streamlit API cancel leaves no layer', async ({ page, request }) => {
  test.setTimeout(120_000)
  const sessionId = `pw-streamlit-cancel-${Date.now()}`
  await page.goto(`http://127.0.0.1:8501/?sid=${sessionId}`)
  await page.locator('input[type=file]').waitFor({ state: 'attached', timeout: 30_000 })

  const fixture = path.join(process.cwd(), 'tests', 'e2e', 'schools.geojson')
  await page.locator('input[type=file]').setInputFiles(fixture)
  await expect(page.getByText(/Review upload:/)).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: 'Cancel upload' }).click()

  const layers = await request.get('http://127.0.0.1:8001/geoagent/v1/layers', {
    headers: { 'X-Session-Id': sessionId, 'X-UI': 'streamlit' },
  })
  expect(layers.ok()).toBeTruthy()
  expect((await layers.json()).layers).toEqual([])
})
