import { expect, test, type Page } from '@playwright/test';

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true });

test('explode the organizer, follow the steps and count the printed instances', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('#count')).toHaveText('2');
  await button(page, 'Build').click();
  // Exclude the floating toolbars and their hover transitions from pose checks.
  const model = () => page.screenshot({clip:{x:80,y:160,width:800,height:520}});
  await expect(page.locator('#assembly')).toContainText('No flat pattern');
  const assembled = await model();
  await button(page, 'Exploded').click();
  expect((await model()).equals(assembled)).toBe(false);
  await button(page, 'Step 1 · Tray').click();
  await expect(page.locator('#hint')).toContainText('Tray');
  await button(page, 'Step 2 · Compartment').click();
  await expect(page.locator('#hint')).toContainText('Compartment');
  await button(page, 'Assembled').click();
  expect((await model()).equals(assembled)).toBe(true);
  await page.getByText('Count printed copies').click();
  await page.getByLabel('Printed tray').check();
  await expect(page.locator('#assembly')).toContainText('Missing: compartment');
  await page.getByLabel('Printed compartment').check();
  await expect(page.locator('#assembly')).toContainText('All copies counted');
  await button(page, 'Exploded').click();
  await button(page, 'Design').click();
  expect((await model()).equals(assembled)).toBe(true);
});

test.describe('touch assembly', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('a thickness edit retires steps and cutting templates until a fresh kit is made', async ({ page }) => {
    await page.goto('/?project=shelf');
    const thickness = page.getByRole('spinbutton', { name: 'Thickness' });
    await expect(thickness).toHaveValue('18');
    await button(page, 'Build').tap();
    const kit = page.locator('#assembly');
    await expect(kit).toContainText('2 × Side');
    await expect(kit).toContainText('100 × 120 × 18 mm');
    await expect(kit).toContainText('6 × M4');
    await button(page, 'Step 3 · Top').tap();
    await button(page, 'Design').tap();
    await thickness.fill('20');
    await thickness.press('Enter');
    await expect(button(page, 'Save')).toBeEnabled();
    await button(page, 'Build').tap();
    await expect(kit).toContainText('Out of date');
    await expect(button(page, 'Step 3 · Top')).not.toBeVisible();
    await expect(button(page, 'Download patterns')).not.toBeVisible();
    await button(page, 'Update').tap();
    await expect(kit).toContainText('100 × 120 × 20 mm');
    await expect(button(page, 'Step 3 · Top')).toBeVisible();
    const download = page.waitForEvent('download');
    await button(page, 'Download patterns').tap();
    expect((await download).suggestedFilename()).toBe('shelf-patterns.pdf');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  });
});
