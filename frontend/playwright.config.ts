import { defineConfig, devices } from '@playwright/test'
import path from 'node:path'

const frontendRoot = process.cwd()
const projectRoot = path.resolve(frontendRoot, '..')
const python = process.platform === 'win32'
  ? path.join(projectRoot, '.venv', 'Scripts', 'python.exe')
  : path.join(projectRoot, '.venv', 'bin', 'python')
const apiCommand = `"${python}" -m uvicorn geoagent.main:app --host 127.0.0.1 --port 8001`
const streamlitCommand = `"${python}" -m streamlit run ../geoagent/ui/app.py --server.port 8501 --server.address 127.0.0.1 --browser.gatherUsageStats false`

export default defineConfig({
  testDir: './tests/e2e',
  outputDir: './test-results',
  fullyParallel: false,
  workers: 1,
  reporter: [
    ['html', { open: 'never', outputFolder: 'playwright-report' }],
    ['list'],
  ],
  use: {
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'react',
      testMatch: 'react.critical.spec.ts',
      use: {
        ...devices['Desktop Chrome'],
        baseURL: 'http://127.0.0.1:5173',
      },
    },
    {
      name: 'streamlit',
      testMatch: 'streamlit.spec.ts',
      use: {
        ...devices['Desktop Chrome'],
        baseURL: 'http://127.0.0.1:8501',
      },
    },
  ],
  webServer: [
    {
      command: apiCommand,
      cwd: projectRoot,
      url: 'http://127.0.0.1:8001/health',
      reuseExistingServer: true,
      timeout: 120_000,
      env: {
        ...process.env,
        GEOAGENT_DEPLOYMENT_MODE: 'local',
      },
    },
    {
      command: 'npm run dev -- --host 127.0.0.1',
      url: 'http://127.0.0.1:5173',
      reuseExistingServer: true,
      timeout: 120_000,
    },
    {
      command: streamlitCommand,
      cwd: frontendRoot,
      url: 'http://127.0.0.1:8501',
      reuseExistingServer: true,
      timeout: 120_000,
      env: {
        ...process.env,
        GEOAGENT_USE_API: '1',
        GEOAGENT_API_URL: 'http://127.0.0.1:8001',
      },
    },
    {
      command: `"${python}" -m uvicorn geoagent.main:app --host 127.0.0.1 --port 8011`,
      cwd: projectRoot,
      url: 'http://127.0.0.1:8011/health',
      reuseExistingServer: true,
      timeout: 120_000,
      env: {
        ...process.env,
        GEOAGENT_DEPLOYMENT_MODE: 'local',
        RATE_LIMIT_QUERY: '2/minute',
      },
    },
  ],
})
