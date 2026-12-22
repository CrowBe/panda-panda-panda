import { expect, test } from '@playwright/test';

test('a reviewed pin change expires the hinge sweep and assembly steps before export', async ({ page }) => {
  // Work on a draft only. No writes to this or any other seeded project.
  await page.goto('/?project=hinged');
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  await expect(page.locator('#count')).toHaveText('4');
  const bore = page.getByRole('spinbutton', { name: 'Bore' });
  await expect(bore).toHaveValue('3.5');
  await button('Motion').click();
  const panel = page.locator('#motionDialog');
  await expect(panel).toContainText('compartment → lid · 0 to 90 deg');
  await button('Run sweep').click();
  const scrub = panel.getByRole('slider');
  await expect(scrub).toBeEnabled();
  await scrub.press('End');
  await expect(panel).toContainText('lid · 90.00 deg');
  await page.keyboard.press('Escape');
  await button('Build').click();
  await expect(button('Step 4 · Pin')).toBeVisible();
  await button('Design').click();

  await button('Pin features').click();
  await button('Shaft').click();
  await button('Chat').click();
  await page.getByLabel('Edit request').fill('Change the pin diameter to 3.2 mm.');
  await button('Review request').click();
  const { base_revision, draft_id, selection } = JSON.parse(await page.locator('#packet').inputValue());
  expect(selection).toMatchObject({ instance: 'pin', feature: 'shaft', dimensions: { pin_diameter: 3 } });
  await button('Cancel').click();
  await page.locator('#reply').fill(JSON.stringify({ base_revision, draft_id,
    edits: [{ op: 'set_dimension', name: 'pin_diameter', value: 3.2 }] }));
  await button('Preview reply').click();
  await expect(bore).toHaveValue('3.7');
  await expect(bore).toBeDisabled();
  await button('Motion').click();
  await expect(panel).toContainText('Out of date');
  await expect(scrub).toBeDisabled();
  await page.keyboard.press('Escape');
  await button('Build').click();
  await expect(page.locator('#kitStatus')).toContainText('Out of date');
  await button('Update').click();
  await expect(page.locator('#kitStatus')).toContainText('Draft');
  await expect(page.locator('#cutList')).toContainText('No flat pattern');
  await button('Export').click();
  const download = page.waitForEvent('download');
  await button('3MF · Meshes with display colors').click();
  expect((await download).suggestedFilename()).toBe('hinged.3mf');
  await page.reload();
  await expect(bore).toHaveValue('3.5');
});
