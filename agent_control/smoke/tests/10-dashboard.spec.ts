import { test, expect } from '@playwright/test';
import { loginAs, screenshotPath } from '../lib/auth';

test.describe('dashboard smoke', () => {
  test('smoke lecturer sees CDP Builder and not Certificates tile', async ({ page }) => {
    await loginAs(page, 'lecturer');

    await expect(page).toHaveURL(/\/(\?.*)?$/);
    await expect(page.getByRole('heading', { name: 'CDP Builder' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Certificates & Recognition' })).toHaveCount(0);

    await page.screenshot({ path: screenshotPath('002-dashboard-lecturer.png'), fullPage: true });
  });
});
