import { test, expect } from '@playwright/test';
import { screenshotPath } from '../lib/auth';

test.describe('login page', () => {
  test('loads login form', async ({ page }) => {
    await page.goto('/accounts/login/');

    await expect(page.getByRole('heading', { name: 'Login' })).toBeVisible();
    await expect(page.locator('input[name="username"]')).toBeVisible();
    await expect(page.locator('input[name="password"]')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible();

    await page.screenshot({ path: screenshotPath('001-login-page.png'), fullPage: true });
  });
});
