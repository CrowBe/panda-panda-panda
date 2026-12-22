import { expect, test } from '@playwright/test';

test('sweep the organizer, scrub contacts, replay, then retire frames after an edit', async ({page}) => {
  await page.goto('/');
  await expect(page.locator('#count')).toHaveText('2');
  const open = page.getByRole('button', {name:'Motion', exact:true});
  await open.click();
  const panel = page.locator('#motionDialog');
  const scrub = panel.getByRole('slider');
  await panel.getByRole('button', {name:'Run sweep'}).click();
  await expect(scrub).toBeEnabled();
  await expect(panel).toContainText('tray: 20.00 mm');
  const model = panel.getByLabel('Motion preview');
  const rest = await model.screenshot();
  await scrub.press('End');
  await expect(panel).toContainText('55.00 mm');
  await expect(panel).toContainText('No box contact at this frame');
  expect(await model.screenshot()).not.toEqual(rest);
  await panel.getByRole('button', {name:'Reset'}).click();
  await expect(scrub).toHaveValue('0');
  await panel.getByRole('button', {name:'Play'}).click();
  await expect(scrub).not.toHaveValue('0');
  await page.keyboard.press('Escape');
  await expect(panel).not.toBeVisible();
  await expect(page.locator('#save')).toBeDisabled();
  const width = page.getByLabel('Left width');
  await width.fill('41');
  await width.press('Enter');
  await expect(page.locator('#save')).toBeEnabled();
  await open.click();
  await expect(panel).toContainText('Out of date');
  await expect(scrub).toBeDisabled();
});

test.describe('touch motion', () => {
  test.use({viewport:{width:390,height:844}, hasTouch:true, isMobile:true});
  test('push against gravity and invalidate playback on a load change', async ({page}) => {
    await page.goto('/');
    await expect(page.locator('#count')).toHaveText('2');
    await page.getByRole('button', {name:'Motion', exact:true}).tap();
    const panel = page.locator('#motionDialog');
    await panel.getByLabel('Mode').selectOption('dynamic');
    await panel.getByLabel('Mass').fill('0.1');
    await panel.getByLabel('Inertia').fill('0.00004');
    await panel.getByLabel('Push').fill('1.5');
    await panel.getByRole('button', {name:'Run dynamics'}).tap();
    await expect(panel).toContainText('MuJoCo');
    await panel.getByRole('button', {name:'Play'}).tap();
    await expect(panel).toContainText('0.1000 s');
    const travel = (await panel.locator('output').innerText()).match(/(-?[\d.]+) mm/);
    // ½ × (F/m − g) × t², expressed in mm.
    expect(Math.abs(Number(travel?.[1]) - 25.95)).toBeLessThan(0.2595);
    await panel.getByLabel('Gravity').fill('0');
    await expect(panel).toContainText('Out of date');
    await expect(panel.getByRole('button', {name:'Play'})).toBeDisabled();
    expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await panel.getByRole('button', {name:'Close'}).tap();
    await expect(panel).not.toBeVisible();
  });
});
