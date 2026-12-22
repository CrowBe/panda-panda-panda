import { execFileSync } from 'node:child_process';
import { resolve } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

// Only the embedding host is simulated. Use the resource bundle and saved editor meshes.
async function embed(page: Page, tools: boolean) {
  const html = execFileSync('.venv/bin/python', ['-B', '-c',
    'from builds.service.hosts import viewer_html; print(viewer_html())'],
    { cwd: resolve(__dirname, '../..'), encoding: 'utf8' });
  await page.route('**/frame-test', route => route.fulfill({ contentType: 'text/html', body: '<body></body>' }));
  await page.goto('/frame-test');
  return page.evaluate(async ({html, tools}) => {
    const saved = await (await fetch('/api/project')).json();
    const bytes = new TextEncoder().encode(JSON.stringify({instances: saved.instances}));
    const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
    const result = {project_id: saved.project, revision_id: saved.revision_id, design: saved.design,
      revision_url: `https://projects.example/#project=${saved.project}&revision=${saved.revision_id}`,
      assets: {'preview.json': Array.from(digest, v => v.toString(16).padStart(2, '0')).join('')}};
    const frame = document.createElement('iframe');
    frame.width = '350'; frame.height = '750';
    const send = (obj: object) => frame.contentWindow!.postMessage({jsonrpc: '2.0', ...obj}, '*');
    window.addEventListener('message', ({source, data: {method, id, params}}) => {
      if (source !== frame.contentWindow) return;
      if (method === 'ui/initialize') {
        send({id, result: {protocolVersion: '2026-01-26', hostCapabilities: tools ? {serverTools: {}} : {}}});
      } else if (method === 'ui/notifications/initialized') {
        send({method: 'ui/notifications/tool-input', params: {arguments: {project: saved.project}}});
        send({method: 'ui/notifications/tool-result', params: {structuredContent: result}});
      } else if (method === 'tools/call' && params.name === 'read_preview') {
        const {project, revision, offset} = params.arguments;
        const chunk = bytes.slice(offset, offset + 64000);
        const next = offset + chunk.length;
        send({id, result: {_meta: {data: btoa(String.fromCharCode(...chunk))}, structuredContent: {
          project_id: project, revision_id: revision, next_offset: next < bytes.length ? next : null}}});
      } else if (method === 'tools/call') send({id, error: {code: -32302, message: 'Permission denied'}});
    });
    frame.srcdoc = html;
    document.body.append(frame);
    return result;
  }, {html, tools});
}

test('MCP App displays the exact organizer and keeps its revision visible on denied refresh', async ({ page }) => {
  const result = await embed(page, true);
  const viewer = page.frameLocator('iframe');
  await expect(viewer.locator('#revision')).toContainText(result.revision_id);
  await expect(viewer.getByRole('status')).toContainText('compartment:');
  const model = viewer.locator('#model');
  const before = await model.screenshot();
  await viewer.getByRole('button', {name: 'Rotate'}).press('Enter');
  expect((await model.screenshot()).equals(before)).toBe(false);
  await viewer.getByRole('button', {name: 'Refresh latest'}).click();
  await expect(viewer.getByRole('status')).toContainText('previous revision');
  await expect(viewer.getByRole('link')).toHaveAttribute('href', result.revision_url);
  await expect(viewer.locator('#photo')).toBeHidden();
  await viewer.getByText('Inspect a reference').click();
  await viewer.getByLabel('Model', {exact: true}).setInputFiles({name: 'outline.svg', mimeType: 'image/svg+xml',
    buffer: Buffer.from('<svg><polygon points="0,0 10,0 10,10"/></svg>')});
  await viewer.getByRole('button', {name: 'Send to Panda'}).click();
  await expect(viewer.locator('#report')).toContainText('measured scale');
});

test('fallback retains dimensions and link; ChatGPT sketch selection requires the helper', async ({page}) => {
  const result = await embed(page, false);
  const viewer = page.frameLocator('iframe');
  await expect(viewer.getByRole('status')).toContainText('No inline geometry');
  await expect(viewer.locator('#dimensions')).toContainText('floor: 3 mm');
  await expect(viewer.getByRole('link')).toHaveAttribute('href', result.revision_url);
  await expect(viewer.locator('#import')).toBeHidden();
  await expect(viewer.locator('#photo')).toBeHidden();
  await viewer.locator('body').evaluate(body => {
    const win = body.ownerDocument.defaultView!;
    Object.assign(win, {openai: {
      selectFiles: async () => [{fileId: 'sketch', mimeType: 'image/png'}],
      setWidgetState: (state: {imageIds: string[]}) => { body.dataset.shared = state.imageIds[0]; },
    }});
    win.dispatchEvent(new Event('openai:set_globals'));
  });
  await viewer.getByText('Share a sketch with ChatGPT').click();
  await expect(viewer.locator('#upload')).toBeHidden();
  await viewer.getByRole('button', {name: 'Choose from ChatGPT'}).click();
  await expect(viewer.locator('body')).toHaveAttribute('data-shared', 'sketch');
  const png = await viewer.locator('body').evaluate(body => {
    const win = body.ownerDocument.defaultView!;
    Object.assign((win as any).openai, {uploadFile: async (file: File) => ({fileId: file.name})});
    win.dispatchEvent(new Event('openai:set_globals'));
    return document.createElement('canvas').toDataURL().split(',')[1];
  });
  await viewer.getByLabel('Sketch', {exact: true}).setInputFiles({name: 'private.png', mimeType: 'image/png',
    buffer: Buffer.from(png, 'base64')});
  await expect(viewer.locator('#sketch')).toBeVisible();
  await expect(viewer.locator('body')).toHaveAttribute('data-shared', 'sketch');
  await viewer.getByRole('button', {name: 'Upload preview to ChatGPT'}).click();
  await expect(viewer.locator('body')).toHaveAttribute('data-shared', 'sketch.png');
});
