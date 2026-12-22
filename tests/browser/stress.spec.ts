import { expect, test } from '@playwright/test';

test('a changed load, material or design retires the beam estimate', async ({ page }) => {
  await page.goto('/?project=beam');
  const thickness = page.getByRole('spinbutton', { name: 'Thickness' });
  await expect(thickness).toHaveValue('5');
  const launch = page.getByRole('button', { name: 'Stress', exact: true });
  await launch.click();
  const dialog = page.locator('#stressDialog');
  const estimate = dialog.getByRole('button', { name: 'Estimate' });
  const map = dialog.getByRole('img');
  await estimate.press('Enter');
  await expect(dialog).toContainText('0.794 mm');
  await expect(dialog).toContainText('0.600 MPa');
  await expect(dialog).toContainText('infill');
  await expect(map).toHaveAccessibleName(/Axial stress/);
  await map.press('ArrowRight');
  await expect(dialog).toContainText('from clamp');
  await dialog.getByRole('button', { name: 'Displacement' }).click();
  await expect(map).toHaveAccessibleName(/Displacement/);

  await dialog.getByLabel('Force (N)').fill('1');
  await expect(map).not.toBeVisible();
  await estimate.click();
  await expect(map).toBeVisible();
  await expect(dialog).toContainText('1.59 mm');
  await dialog.getByLabel('Modulus (MPa)').fill('4000');
  await expect(map).not.toBeVisible();
  await estimate.click();
  await expect(map).toBeVisible();
  await expect(dialog).toContainText('0.794 mm');
  await page.keyboard.press('Escape');
  await thickness.fill('10');
  await thickness.press('Enter');
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeEnabled();
  await launch.click();
  await expect(map).not.toBeVisible();
  await expect(dialog).toContainText('Out of date');
  await estimate.click();
  await expect(dialog).toContainText('0.0998 mm');
  await dialog.getByLabel('Loaded face').selectOption('-X');
  await expect(map).not.toBeVisible();
  await estimate.click();
  await expect(dialog.locator('[role=status]')).toContainText('opposite');
  await expect(map).not.toBeVisible();
  await dialog.getByRole('button', { name: 'Close' }).click();
});

test.describe('touch analysis', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('tap a surface on a narrow screen', async ({ page }) => {
    await page.goto('/?project=beam');
    await expect(page.getByRole('spinbutton', { name: 'Thickness' })).toHaveValue('5');
    await page.getByRole('button', { name: 'Stress', exact: true }).tap();
    const dialog = page.locator('#stressDialog');
    await dialog.getByRole('button', { name: 'Estimate' }).tap();
    const map = dialog.getByRole('img');
    await expect(map).toBeVisible();
    await map.tap();
    await expect(dialog).toContainText('from clamp');
    expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  });
});
