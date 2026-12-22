import { test, expect } from '../../tools/testing/node_modules/@playwright/test/index.mjs';
import { isFixtureURL } from '../../tools/testing/network-policy.mjs';
import { startCoverage, saveCoverage } from '../../tools/testing/browser-coverage.mjs';

const ROUTE = '**/kikotools/model_hint/lookup';
const MARKUP = '<img src=x onerror="window.injected = true">';

test.beforeEach(async ({ page, context, browserName, baseURL }) => {
    await startCoverage(page, browserName);
    page.errors = [];
    page.on('pageerror', error => page.errors.push(error.message));
    await context.route('**/*', route => {
        const { href, origin } = new URL(route.request().url());
        if (isFixtureURL(href, baseURL)) return route.continue();
        page.errors.push(`Unexpected external request: ${origin}`);
        return route.abort();
    });
    await page.addInitScript(() => localStorage.setItem('kikotools.embedding_autocomplete.settings', JSON.stringify({ showCustomWords: false, customWordsUrl: '' })));
    await page.goto('/__test__/');
    await expect(page.locator('body')).toHaveAttribute('data-ready', 'true');
});
test.afterEach(async ({ page, browserName }) => {
    await saveCoverage(page, browserName);
    expect(page.errors).toEqual([]);
});

// A loader that feeds a KSampler, with widgets that hold numbers as ComfyUI's do, and the hint node.
async function buildWorkflow(page) {
    return page.evaluate(async () => {
        const { app } = kikoHost;
        const widgets = values => Object.entries(values).map(([name, value]) => ({ name, value, options: {}, callback() { this.called = value; } }));
        app.graph.getLink = () => ({ origin_id: 'loader', origin_slot: 0 });
        const graph = app.graph;
        graph.add({ id: 'loader', type: 'UNETLoader', title: 'Load', mode: 0, graph, inputs: [], outputs: [{ type: 'MODEL' }],
            widgets: widgets({ unet_name: 'Krea2/model.safetensors' }) });
        graph.add({ id: 'sampler', type: 'KSampler', title: 'KSampler', mode: 0, graph, inputs: [{ name: 'model', type: 'MODEL', link: 1 }],
            outputs: [{ type: 'LATENT' }], widgets: widgets({ steps: 20, cfg: 8, sampler_name: 'euler', scheduler: 'normal' }) });
        return kikoHost.createNode('KikoModelHint');
    });
}

const answer = (steps, origin = 'Civitai description') => ({ status: 'done', message: '', settings: {
    steps: { value: steps, origin }, cfg: { value: 1, origin }, sampler: { value: null, origin: '' }, scheduler: { value: 'simple', origin },
} });
const samplerValues = page => page.evaluate(() => kikoHost.nodes.get('sampler').widgets.map(widget => widget.value));

test('settings are looked up with progress, applied, and marked out of date', async ({ page }) => {
    const bodies = [];
    await page.route(ROUTE, async route => {
        bodies.push(route.request().postDataJSON());
        if (bodies.length === 1) return route.fulfill({ json: { status: 'hashing', done: 1, total: 4 } });
        return route.fulfill({ json: answer(bodies.at(-1).recheck ? 9 : 8, MARKUP) });
    });
    await buildWorkflow(page);
    const panel = page.locator('.ca-model-hint');
    const apply = panel.getByRole('button', { name: 'Apply' });
    const recheck = panel.getByRole('button', { name: 'Check Civitai again' });
    await expect(panel.getByRole('status')).toContainText('Looks up');
    expect(bodies).toEqual([]);
    await panel.getByRole('button', { name: 'Get settings' }).click();
    await expect(panel).toContainText('Reading the model file once to identify it: 25%');
    await expect(panel.getByRole('button', { name: 'Get settings' })).toBeDisabled();
    await expect(panel.getByRole('row', { name: /Steps 8/ })).toContainText(MARKUP);
    await expect(panel.getByRole('row', { name: /Sampler/ })).toContainText('not found');
    expect(await page.evaluate(() => window.injected)).toBeUndefined();
    await expect(panel).toContainText('KSampler #sampler now: Steps 20 · CFG 8 · Sampler euler · Scheduler normal');
    await apply.click();
    expect(await samplerValues(page)).toEqual([8, 1, 'euler', 'simple']);
    await expect(panel).toContainText('Set 3 values.');
    await expect(panel).toContainText('now: Steps 8 · CFG 1');
    await expect(apply).toBeFocused();
    await recheck.click();
    await expect(panel.getByRole('row', { name: /Steps 9/ })).toBeVisible();
    expect(bodies).toEqual([
        { model: 'Krea2/model.safetensors', recheck: false }, { model: 'Krea2/model.safetensors', recheck: false },
        { model: 'Krea2/model.safetensors', recheck: true },
    ]);
    await page.evaluate(() => { kikoHost.nodes.get('loader').widgets[0].value = 'other.safetensors'; });
    await expect(panel).toContainText('Out of date');
    await expect(apply).toBeDisabled();
    await expect(recheck).toBeDisabled();
    expect(bodies).toHaveLength(3);
});

test('an entry that went out of date since the last refresh is not applied or looked up', async ({ page }) => {
    let requests = 0;
    await page.route(ROUTE, route => { requests += 1; return route.fulfill({ json: answer(8) }); });
    await buildWorkflow(page);
    const panel = page.locator('.ca-model-hint');
    await panel.getByRole('button', { name: 'Get settings' }).click();
    await expect(panel.getByRole('row', { name: /Steps 8/ })).toBeVisible();
    // The refresh once a second leaves a panel alone that has nothing new to show.
    await page.evaluate(() => { document.querySelector('.ca-hint-entry').dataset.kept = 'true'; });
    await page.waitForTimeout(1200);
    await expect(panel.locator('.ca-hint-entry')).toHaveAttribute('data-kept', 'true');
    for (const name of ['Apply', 'Check Civitai again']) {
        await page.evaluate(name => {
            const [widget] = kikoHost.nodes.get('loader').widgets;
            widget.value = 'other.safetensors';
            [...document.querySelectorAll('.ca-model-hint button')].find(button => button.textContent === name).click();
            widget.value = 'Krea2/model.safetensors';
        }, name);
        await expect(panel.getByRole('button', { name })).toBeEnabled();
    }
    expect(await samplerValues(page)).toEqual([20, 8, 'euler', 'normal']);
    expect(requests).toBe(1);
});

test('a failed lookup says why, and removing the node ends a lookup', async ({ page }) => {
    let requests = 0;
    let reply = { status: 404, json: { error: 'This model is not in a model folder of this ComfyUI.' } };
    await page.route(ROUTE, route => { requests += 1; return route.fulfill(reply); });
    const id = await buildWorkflow(page);
    const panel = page.locator('.ca-model-hint');
    const lookup = panel.getByRole('button', { name: 'Get settings' });
    await lookup.click();
    await expect(panel.locator('.ca-hint-message[data-error="true"]')).toContainText('not in a model folder');
    await expect(panel.getByRole('button', { name: 'Apply' })).toBeDisabled();
    reply = { json: { status: 'hashing', done: 0, total: 9 } };
    await lookup.click();
    await expect(panel).toContainText('Reading the model file');
    await page.evaluate(id => kikoHost.removeNode(id), id);
    await expect(panel).toHaveCount(0);
    await page.waitForTimeout(600); // one more poll interval
    const after = requests;
    await page.waitForTimeout(1200);
    expect(requests).toBe(after);
});
