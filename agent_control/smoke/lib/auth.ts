import { Page, expect } from '@playwright/test';
import { passwordForPersona, resolvePersona, SmokePersonaConfig } from './roles';

export async function loginAs(page: Page, persona?: string): Promise<SmokePersonaConfig> {
  const config = resolvePersona(persona);
  const password = passwordForPersona(config);

  await page.goto('/accounts/login/');
  await expect(page.getByRole('heading', { name: 'Login' })).toBeVisible();

  await page.locator('input[name="username"]').fill(config.username);
  await page.locator('input[name="password"]').fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();

  await page.waitForURL((url) => !url.pathname.includes('/accounts/login'), { timeout: 15_000 });
  return config;
}

export function screenshotPath(filename: string): string {
  const base = process.env.SMOKE_OUTPUT_DIR || 'test-output';
  return `${base}/screenshots/${filename}`;
}
