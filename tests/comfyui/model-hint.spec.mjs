import { test, expect } from '../../tools/testing/node_modules/@playwright/test/index.mjs';
import { installHost } from './host-setup.mjs';

installHost(test, expect);

const FOUND = { steps: 8, cfg: 1.5, sampler: 'er_sde', scheduler: 'simple' };
const BEFORE = [20, 8, 'euler', 'simple'];
const AFTER = [8, 1.5, 'er_sde', 'karras'];

// Civitai is faked: the page never reaches the lookup route of the host.
async function fakeLookups(page, answers) {
    const asked = [];
    await page.route('**/kikotools/model_hint/lookup', route => {
        const { model } = route.request().postDataJSON();
        asked.push(model);
        const found = answers[model] ?? {};
        const settings = Object.fromEntries(['steps', 'cfg', 'sampler', 'scheduler'].map(id => [
            id, { value: found[id] ?? null, origin: found[id] === undefined ? '' : 'Civitai description' },
        ]));
        return route.fulfill({ json: { status: 'done', settings, message: '' } });
    });
    return asked;
}

// Loader > LoRA > KSampler, and the same model into a subgraph whose steps are set on the outside.
async function buildWorkflow(page) {
    await page.evaluate(async () => {
        const { app } = await import('/scripts/app.js');
        const add = (type, x, y) => {
            const node = LiteGraph.createNode(type);
            node.pos = [x, y];
            app.graph.add(node);
            return node;
        };
        const loader = add('UNETLoader', 0, 0);
        loader.widgets.find(widget => widget.name === 'unet_name').value = 'Krea2/model.safetensors';
        const lora = add('LoraLoaderModelOnly', 0, 200);
        const sampler = add('KSampler', 400, 0);
        const inner = add('KSamplerAdvanced', 400, 400);
        const hint = add('KikoModelHint', 800, 0);
        loader.connect(0, lora, 0);
        lora.connect(0, sampler, 0);
        loader.connect(0, inner, 0);
        const { node: host, subgraph } = app.graph.convertToSubgraph(new Set([inner]));
        const nested = subgraph.nodes.find(node => node.type === 'KSamplerAdvanced');
        subgraph.addInput('steps', 'INT').connect(nested.inputs.find(input => input.name === 'steps'), nested);
        host.widgets.find(widget => widget.name === 'steps').value = 30;
        app.canvas.centerOnNode(hint);
        app.canvas.setDirty(true, true);
        app.extensionManager.workflow.activeWorkflow.changeTracker.reset?.();
    });
}

async function setRenderer(page, renderer) {
    await page.evaluate(async renderer => {
        const { app } = await import('/scripts/app.js');
        await app.ui.settings.setSettingValue('Comfy.VueNodes.Enabled', renderer);
    }, renderer);
    await expect.poll(() => page.evaluate(() => LiteGraph.vueNodesMode)).toBe(renderer);
}

function readValues(page) {
    return page.evaluate(async () => {
        const { app } = await import('/scripts/app.js');
        const names = ['steps', 'cfg', 'sampler_name', 'scheduler'];
        const values = node => names.map(name => node.widgets.find(widget => widget.name === name).value);
        const host = app.rootGraph.nodes.find(node => node.subgraph);
        const nested = host.subgraph.nodes.find(node => node.type === 'KSamplerAdvanced');
        return {
            sampler: values(app.rootGraph.nodes.find(node => node.type === 'KSampler')),
            nested: values(nested).slice(1),
            outerSteps: host.widgets.find(widget => widget.name === 'steps').value,
        };
    });
}

test('settings reach KSamplers behind a LoRA and in a subgraph, in one undo step', async ({ page }, testInfo) => {
    const asked = await fakeLookups(page, { 'Krea2/model.safetensors': { ...FOUND, scheduler: 'karras' } });
    await buildWorkflow(page);
    const panel = page.locator('.ca-model-hint');
    await panel.getByRole('button', { name: 'Get settings' }).click();
    await expect(panel.getByRole('row', { name: /Steps 8/ })).toBeVisible();
    await expect(panel).toContainText('Steps 30');
    const before = await readValues(page);
    expect(before.sampler).toEqual(BEFORE);
    await panel.getByRole('button', { name: 'Apply' }).click();
    const applied = { sampler: AFTER, nested: AFTER.slice(1), outerSteps: 8 };
    expect(await readValues(page)).toEqual(applied);
    await expect(panel.locator('.ca-hint-message')).toHaveText('Set 8 values.');
    await page.screenshot({ path: testInfo.outputPath('ModelHint-applied.png') });

    await page.evaluate(async () => (await import('/scripts/app.js')).app.extensionManager.command.execute('Comfy.Undo'));
    await expect.poll(() => readValues(page)).toEqual(before);
    // Undo builds the panel anew. In Nodes 2.0 this frontend mounts no DOM widget again after an undo, of any
    // node (later ones do); switching the renderer mounts it. The new panel still has the results.
    if (testInfo.project.metadata.initialRenderer) {
        for (const renderer of [false, true]) await setRenderer(page, renderer);
    }
    await expect(panel.getByRole('row', { name: /Steps 8/ })).toBeVisible();
    await expect(panel).toContainText('Steps 30');
    await page.evaluate(async () => (await import('/scripts/app.js')).app.extensionManager.command.execute('Comfy.Redo'));
    await expect.poll(() => readValues(page)).toEqual(applied);
    expect(asked).toEqual(['Krea2/model.safetensors']);
});

test('the node is not queued, and saves nothing of its panel', async ({ page }) => {
    await fakeLookups(page, { 'Krea2/model.safetensors': FOUND });
    await buildWorkflow(page);
    await page.locator('.ca-model-hint').getByRole('button', { name: 'Get settings' }).click();
    await expect(page.locator('.ca-model-hint').getByRole('row', { name: /Steps 8/ })).toBeVisible();
    const { queued, saved } = await page.evaluate(async () => {
        const { app } = await import('/scripts/app.js');
        const { output, workflow } = await app.graphToPrompt();
        return { queued: Object.values(output).map(node => node.class_type), saved: workflow.nodes.find(node => node.type === 'KikoModelHint') };
    });
    expect(queued).toContain('KSampler');
    expect(queued).not.toContain('KikoModelHint');
    expect(saved).toBeTruthy();
    expect((saved.widgets_values ?? []).filter(Boolean)).toEqual([]);
    expect(JSON.stringify(saved)).not.toContain('Civitai');
});

test('the panel survives a renderer switch, resizing and removal', async ({ page }, testInfo) => {
    await fakeLookups(page, { 'Krea2/model.safetensors': FOUND, 'other.safetensors': { steps: 12 } });
    await buildWorkflow(page);
    const panel = page.locator('.ca-model-hint');
    await panel.getByRole('button', { name: 'Get settings' }).click();
    for (const renderer of [false, true, false]) {
        await setRenderer(page, renderer);
        await expect(panel).toHaveCount(1);
        await expect(panel.getByRole('row', { name: /Steps 8/ })).toBeVisible();
        const box = await panel.boundingBox();
        expect(box.height).toBeGreaterThan(150);
        await page.screenshot({ path: testInfo.outputPath(`ModelHint-vue-${renderer}.png`) });
    }
    await page.evaluate(async () => {
        const { app } = await import('/scripts/app.js');
        const loader = app.rootGraph.nodes.find(node => node.type === 'UNETLoader');
        loader.widgets.find(widget => widget.name === 'unet_name').value = 'other.safetensors';
    });
    await expect(panel).toContainText('Out of date');
    await expect(panel.getByRole('button', { name: 'Apply' })).toBeDisabled();
    await page.evaluate(async () => {
        const { app } = await import('/scripts/app.js');
        app.graph.remove(app.rootGraph.nodes.find(node => node.type === 'KikoModelHint'));
    });
    await expect(panel).toHaveCount(0);
});
