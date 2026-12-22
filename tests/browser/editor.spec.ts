import { expect, test, type Page } from '@playwright/test';

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true });
const width = (page: Page, side: string) => page.getByRole('spinbutton', { name: `${side} width` });

async function resize(page: Page, side: string, value: number) {
  await width(page, side).fill(String(value));
  await width(page, side).press('Enter');
  await expect(button(page, 'Save')).toBeEnabled();
}

test('circle one opening, exchange a scoped proposal, replay, reload and compare a competing tab', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('/');
  await expect(width(page, 'Left')).toHaveValue('40');
  const other = await context.newPage();
  await other.goto('/');
  await resize(other, 'Right', 43);
  await page.bringToFront();
  await page.selectOption('#view', 'Top');
  await button(page, 'Circle').click();
  const box = (await page.locator('#model').boundingBox())!;
  for (let i=0; i<=16; i++) {
    const angle = i*Math.PI/8;
    await page.mouse.move(box.x+box.width*.23+98*Math.cos(angle), box.y+box.height*.5+98*Math.sin(angle));
    if (!i) await page.mouse.down();
  }
  await page.mouse.up();
  await expect(page.locator('#target')).toHaveText('Tray / Left');
  await page.getByLabel('Edit request').fill('Widen this opening by 2 mm.');
  await button(page, 'Review request').click();
  await button(page, 'Copy request').click();
  await expect(page.locator('#copy')).toHaveText('Copied');
  const request = JSON.parse(await page.evaluate(() => navigator.clipboard.readText()));
  expect(request.selection).toMatchObject({ instance: 'tray', feature: 'left', dimensions: { left_width: 40 } });
  expect(request.selection.coordinates[0]).toBeCloseTo(-48, 0);
  expect(request.protected_dimensions).toEqual({ floor: 3 });
  expect(JSON.stringify(request)).not.toMatch(/right_width|compartment|cup_width/);
  await button(page, 'Cancel').click();
  const { base_revision, draft_id } = request;
  const reply = async (proposal: object) => {
    await page.locator('#reply').fill(JSON.stringify({ base_revision, draft_id, ...proposal }));
    await button(page, 'Preview reply').click();
  };
  await reply({ question: 'Should the depth change?' });
  await expect(page.locator('#answer')).toHaveText('Should the depth change?');
  const good = await page.locator('#model').screenshot();
  await reply({ edits: [{ op: 'inflate' }] });
  await expect(page.locator('#notice')).toContainText('inflate');
  expect(await page.locator('#model').screenshot({ style: '#notice { visibility: hidden }' })).toEqual(good);
  const edit = { op: 'set_dimension', name: 'left_width', value: 42 };
  await reply({ edits: [edit] });
  await expect(page.locator('#before')).toBeVisible();
  await expect(width(page, 'Left')).toHaveValue('42');
  await expect(width(page, 'Right')).toHaveValue('40');
  await button(page, 'Chat').click();
  await reply({ edits: [{ ...edit, value: 41 }] });
  await expect(page.getByRole('dialog')).toContainText('42 → 41');
  await button(page, 'Keep editing').click();
  await button(page, 'Design').click();
  await expect(width(page, 'Left')).toHaveValue('42');
  await button(page, 'Undo').click();
  await expect(width(page, 'Left')).toHaveValue('40');
  await button(page, 'Redo').click();
  await expect(width(page, 'Left')).toHaveValue('42');
  await button(page, 'Save').click();
  await expect(page.locator('#revision')).toHaveText('r2');
  await page.reload();
  await expect(width(page, 'Left')).toHaveValue('42');
  await expect(width(page, 'Right')).toHaveValue('40');
  await other.bringToFront();
  await button(other, 'Save').click();
  await expect(other.getByRole('dialog')).toContainText('Stale base');
  await button(other, 'Compare latest').click();
  await expect(other.locator('#before b')).toHaveText('Latest');
  await expect(width(other, 'Right')).toHaveValue('43');
  await other.close();
  await page.locator('#history').click();
  await button(page, 'Restore').click();
  await expect(page.locator('#revision')).toHaveText('r3');
  await expect(width(page, 'Left')).toHaveValue('40');
  await button(page, 'Export').click();
  const download = page.waitForEvent('download');
  await page.getByText('STEP · Solids without history').click();
  expect((await download).suggestedFilename()).toBe('organizer.step');
});

test('draw a closed outline and drag its dimension handle', async ({page}) => {
  await page.goto('/?project=outline');
  await expect(page.locator('#empty')).toBeVisible();
  await button(page, 'Sketch').click();
  const paper = (await page.locator('#paper').boundingBox())!;
  await page.mouse.move(paper.x+120,paper.y+90);
  await page.mouse.down();
  for (const [x,y] of [[360,90],[360,240],[120,240],[120,90]]) {
    await page.mouse.move(paper.x+x,paper.y+y,{steps:6});
  }
  await page.mouse.up();
  await button(page,'Extrude').click();
  await expect(page.getByLabel('Sketch1 height')).toHaveValue('4');
  const handle = (await page.locator('.handle').boundingBox())!;
  await page.mouse.move(handle.x+8,handle.y+5);
  await page.mouse.down();
  await page.mouse.move(handle.x+28,handle.y+5);
  await page.mouse.up();
  await expect(page.locator('#size')).toContainText('× 6 mm');
  await button(page,'Undo').click();
  await expect(page.getByLabel('Sketch1 height')).toHaveValue('4');
});

test('a photo stays local on cancel; only a scaled, reviewed crop reaches the clipboard', async ({page, context}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('/');
  await expect(width(page, 'Left')).toBeVisible();
  const requests: string[] = [];
  page.on('request', req => { if (req.url().startsWith('http')) requests.push(req.url()); });
  const downloads: string[] = [];
  page.on('download', download => downloads.push(download.suggestedFilename()));
  const png = await page.evaluate(async () => {
    await navigator.clipboard.writeText('untouched');
    const canvas = document.createElement('canvas');
    canvas.width = 400; canvas.height = 200;
    const ctx = canvas.getContext('2d')!;
    ctx.fillStyle = 'orange'; ctx.fillRect(0,0,200,200);
    ctx.fillStyle = 'blue'; ctx.fillRect(200,0,200,200);
    return canvas.toDataURL().split(',')[1];
  });
  await button(page, 'Chat').click();
  for (const cancel of [true,false]) {
    await button(page, 'Crop photo').click();
    await page.locator('#image').setInputFiles({name:'private.png', mimeType:'image/png', buffer:Buffer.from(png,'base64')});
    const canvas = page.locator('#photoCanvas');
    await expect(canvas).toBeVisible();
    const box = (await canvas.boundingBox())!;
    await page.mouse.move(box.x+25,box.y+20);
    await page.mouse.down();
    await page.mouse.move(box.x+175,box.y+140);
    await page.mouse.up();
    await button(page, 'Review crop').click();
    await expect(page.getByRole('dialog')).toContainText('reference width');
    await page.locator('#reference').fill('36');
    await button(page, 'Review crop').click();
    if (cancel) {
      await button(page, 'Cancel').click();
      expect(await page.evaluate(()=>navigator.clipboard.readText())).toBe('untouched');
      expect(downloads).toEqual([]);
    }
  }
  const packet = await page.locator('#packet').inputValue();
  expect(JSON.parse(packet).photo.width_mm).toBe(36);
  expect(packet).not.toMatch(/private|organizer|base64/);
  await button(page, 'Copy crop').click();
  await expect(page.locator('#copyImage')).toHaveText('Copied');
  const crop = await page.evaluate(async () => {
    const [item] = await navigator.clipboard.read();
    const image = await createImageBitmap(await item.getType('image/png'));
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d')!;
    ctx.drawImage(image,0,0);
    return {width:image.width, pixel:[...ctx.getImageData(image.width-1,1,1,1).data]};
  });
  expect(crop.width).toBeLessThan(200);
  expect(crop.pixel).toEqual([255,165,0,255]);
  expect(requests).toEqual([]);
});

test('without WebGL: static model, keyboard, fresh findings and revision controls', async ({page}) => {
  await page.addInitScript(() => {
    const get = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(type, ...args) {
      return type === 'webgl2' ? null : Reflect.apply(get, this, [type,...args]);
    };
  });
  await page.goto('/');
  await expect(width(page,'Left')).toBeVisible();
  await expect(page.locator('#fallback')).toBeVisible();
  await page.locator('#model').press('ArrowRight');
  await page.locator('#model').press('=');
  await expect(page.locator('#zoom')).toHaveText('120%');
  expect(await page.locator('#model').evaluate((c: HTMLCanvasElement) => c.getContext('2d')!.getImageData(c.width/2,c.height/2,1,1).data[3])).toBe(255);
  await button(page,'Section').click();
  await page.selectOption('#axis','Z');
  await expect(page.locator('#cutLabel')).toHaveText('17 mm');
  await button(page,'Section').click();
  await button(page,'Checks').click();
  await expect(page.locator('#checks')).toContainText('overhang');
  await button(page,'Design').click();
  await resize(page,'Left',41);
  const recheck = page.waitForRequest('**/api/checks');
  await button(page,'Checks').click();
  expect((await recheck).postDataJSON().edits).toContainEqual({op:'set_dimension',name:'left_width',value:41});
  await expect(page.locator('#checks')).toContainText('overhang');
  await button(page,'Design').click();
  await page.keyboard.press('Control+z');
  await expect(width(page,'Left')).toHaveValue('40');
  await page.locator('#history').press('Enter');
  await expect(page.getByRole('dialog')).toContainText('Current');
});

test('sketch planes orient both profile axes and extrusion in world space', async ({page}) => {
  for (const [plane, expected] of Object.entries({XY:[40,20,4], XZ:[40,4,20], YZ:[4,40,20]})) {
    await page.goto('/?project=plane-' + plane.toLowerCase());
    await expect(page.locator('#empty')).toBeVisible();
    await button(page, 'Sketch').click();
    await page.selectOption('#plane', plane);
    const paper = page.locator('#paper');
    const box = (await paper.boundingBox())!;
    for (const [x,y] of [[6,4],[14,4],[14,8],[6,8]]) {
      await paper.click({position:{x:box.width*x/20, y:box.height*y/12}});
    }
    const preview = page.waitForResponse(r => r.url().endsWith('/api/preview'));
    await button(page, 'Extrude').click();
    const scene = await (await preview).json();
    expected.forEach((size,i) => expect(scene.instances[0].dimensions_mm[i], plane).toBeCloseTo(size));
  }
});

test.describe('touch workspace', () => {
  test.use({ viewport:{ width:390, height:844 }, hasTouch:true, isMobile:true });
  test('tap two points, sketch in a blank design and download', async ({page}) => {
    await page.goto('/');
    await expect(width(page,'Left')).toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.selectOption('#view','Top');
    await button(page,'Measure').tap();
    const canvas = page.locator('#model');
    const box = (await canvas.boundingBox())!;
    for (const x of [.23,.5]) await canvas.tap({position:{x:box.width*x,y:box.height*.5}});
    await expect(page.locator('#hint')).toContainText('Distance:');
    await page.goto('/?project=hand-drawn');
    await expect(page.locator('#empty')).toBeVisible();
    await button(page,'Sketch').tap();
    await page.selectOption('#plane','XZ');
    for (const [x,y] of [[80,45],[235,45],[235,140],[80,140]]) await page.locator('#paper').tap({position:{x,y}});
    await button(page,'Ask chat').tap();
    await button(page,'Review request').tap();
    const request = JSON.parse(await page.locator('#packet').inputValue());
    expect(request.sketch.plane).toBe('XZ');
    expect(request.sketch.coordinates).toHaveLength(4);
    await button(page,'Cancel').tap();
    await button(page,'Sketch').tap();
    await button(page,'Extrude').tap();
    await expect(page.getByLabel('Sketch1 height')).toHaveValue('4');
    await button(page,'Save').tap();
    await expect(page.locator('#revision')).toHaveText('r1');
    await page.reload();
    await expect(page.getByLabel('Sketch1 height')).toHaveValue('4');
    await page.locator('#history').tap();
    await expect(page.getByRole('dialog')).toContainText('Current');
    await button(page,'Close').tap();
    await button(page,'Export').tap();
    const download = page.waitForEvent('download');
    await page.getByText('STL · Single mesh in mm, no colors').tap();
    expect((await download).suggestedFilename()).toBe('hand-drawn.stl');
  });
});
