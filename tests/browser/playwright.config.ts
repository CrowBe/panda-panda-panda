import { defineConfig } from '@playwright/test';

const baseURL = 'http://127.0.0.1:18765';
export default defineConfig({
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  use: { baseURL, viewport: { width: 1280, height: 800 },
    launchOptions: { executablePath: process.env.CHROME_BIN } },
  webServer: {
    // Never edit a maker's project store or reuse their editor server.
    cwd: '../..',
    command: `.venv/bin/python -c "from tempfile import TemporaryDirectory; from builds.editor import make_server; root = TemporaryDirectory(); make_server(root.name,18765).serve_forever()"`,
    url: baseURL,
    gracefulShutdown: { signal: 'SIGINT', timeout: 5000 },
  },
});
