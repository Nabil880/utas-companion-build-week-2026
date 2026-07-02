import { defineConfig } from '@playwright/test';

const baseURL = (process.env.SMOKE_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');

function assertLocalBaseUrl(url: string): void {
  let hostname: string;
  try {
    hostname = new URL(url).hostname.toLowerCase();
  } catch {
    throw new Error(`Invalid SMOKE_BASE_URL: ${url}`);
  }
  const localHosts = new Set(['localhost', '127.0.0.1', '::1']);
  if (!localHosts.has(hostname) && process.env.SMOKE_ALLOW_REMOTE_BASE_URL !== '1') {
    throw new Error(
      `Refusing non-local SMOKE_BASE_URL=${url}. Set SMOKE_ALLOW_REMOTE_BASE_URL=1 to override.`
    );
  }
}

assertLocalBaseUrl(baseURL);

// Use system Edge/Chrome by default — avoids Playwright browser downloads on Windows.
// Set SMOKE_BROWSER_CHANNEL=chromium to use bundled browsers (requires `npx playwright install chromium`).
const browserChannel = process.env.SMOKE_BROWSER_CHANNEL || 'msedge';

export default defineConfig({
  testDir: '.',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL,
    channel: browserChannel,
    headless: true,
    viewport: { width: 1280, height: 720 },
    trace: 'off',
    video: 'off',
    screenshot: 'off',
  },
});
