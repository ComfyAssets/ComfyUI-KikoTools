import test from 'node:test';
import assert from 'node:assert/strict';
import { scanWorkflow } from '../../web/ui/model-hint-graph.js';
import { applyReport, describe, groupByModel, isCurrent, LOOKUP_ROUTE, lookUp, planApply, writeWidgets } from '../../web/ui/model-hint.js';
import { FakeGraph, addSampler, link, loader, node } from './model-hint-fixtures.mjs';

const settings = values => Object.fromEntries(['steps', 'cfg', 'sampler', 'scheduler'].map(id => [
    id, { value: values[id] ?? null, origin: values[id] === undefined ? '' : 'Civitai description' },
]));
const FOUND = { steps: 8, cfg: 1, sampler: 'er_sde', scheduler: 'simple' };

function workflow(...models) {
    const graph = new FakeGraph();
    const pairs = models.map(model => {
        const start = loader(graph, model);
        const sampler = addSampler(graph);
        link(graph, start, 0, sampler, 0);
        return { start, sampler };
    });
    return { graph, pairs };
}

function sessionFor(graph, values = FOUND) {
    const entries = groupByModel(scanWorkflow(graph)).map(entry => ({ ...entry, answer: { settings: settings(values) }, message: '' }));
    return { entries, looked: true, busy: false };
}

const shown = (session, graph) => describe(session, scanWorkflow(graph));
const valuesOf = sampler => sampler.widgets.map(widget => widget.value);

test('loaders of one model share an entry that feeds the KSamplers of both', () => {
    const { graph } = workflow('a.safetensors', 'b.safetensors', 'a.safetensors');
    const scan = scanWorkflow(graph);
    assert.deepEqual(groupByModel(scan), [
        { model: 'a.safetensors', loaders: ['1', '5'] }, { model: 'b.safetensors', loaders: ['3'] },
    ]);
    const plan = planApply(sessionFor(graph).entries[0], scan);
    assert.deepEqual([plan.writes.length, plan.manual], [8, []]);
});

test('an entry shows each value, its origin and what the KSampler has now', () => {
    const { graph } = workflow('Krea2/a.safetensors');
    const [entry] = shown(sessionFor(graph, { steps: 8, cfg: 0 }), graph).entries;
    assert.equal(entry.name, 'a.safetensors');
    assert.deepEqual(entry.rows.slice(0, 3), [
        { label: 'Steps', value: '8', origin: 'Civitai description', found: true },
        { label: 'CFG', value: '0', origin: 'Civitai description', found: true },
        { label: 'Sampler', value: 'not found', origin: '', found: false },
    ]);
    assert.deepEqual(entry.samplers, [{ label: 'KSampler #2', current: 'Steps 20 · CFG 8 · Sampler euler · Scheduler normal' }]);
    assert.deepEqual([entry.canApply, entry.canRecheck, entry.warnings], [true, true, []]);
});

test('an entry is out of date when its loader changed, was muted, is gone or was duplicated', () => {
    for (const change of [
        ({ start }) => { start.widgets[0].value = 'b.safetensors'; },
        ({ start }) => { start.mode = 2; },
        ({ start }, graph) => { graph.nodes = graph.nodes.filter(item => item !== start); },
        (_, graph) => { link(graph, loader(graph, 'a.safetensors'), 0, addSampler(graph), 0); },
    ]) {
        const { graph, pairs } = workflow('a.safetensors');
        const session = sessionFor(graph);
        change(pairs[0], graph);
        assert.equal(isCurrent(session.entries[0], scanWorkflow(graph)), false);
        const [entry] = shown(session, graph).entries;
        assert.deepEqual([entry.outdated, entry.canApply, entry.canRecheck], [true, false, false]);
        assert.match(entry.warnings[0], /Out of date/);
        assert.equal(entry.rows[0].value, '8');
    }
});

test('values that were not found are not written', () => {
    const { graph, pairs } = workflow('a.safetensors');
    const { writes } = planApply(sessionFor(graph, { cfg: 1 }).entries[0], scanWorkflow(graph));
    writeWidgets(writes, null);
    assert.deepEqual(valuesOf(pairs[0].sampler), [20, 1, 'euler', 'normal']);
    const nothing = sessionFor(graph, {});
    assert.equal(shown(nothing, graph).entries[0].canApply, false);
    delete nothing.entries[0].answer;
    assert.deepEqual(shown(nothing, graph).entries[0].rows, []);
});

test('a linked value is written at its one-widget source or left to the user', () => {
    const { graph, pairs } = workflow('a.safetensors');
    const [{ sampler }] = pairs;
    const input = name => sampler.inputs.findIndex(item => item.name === name);
    const constant = node(graph, 'INTConstant', { outputs: ['INT'], widgets: { value: 30 } });
    const math = node(graph, 'Math', { inputs: [['a', 'INT']], outputs: ['FLOAT'], widgets: { a: 1, b: 2 } });
    link(graph, constant, 0, sampler, input('steps'));
    link(graph, math, 0, sampler, input('cfg'));
    const session = sessionFor(graph);
    assert.match(shown(session, graph).entries[0].samplers[0].current, /Steps 30 · CFG linked/);
    const plan = planApply(session.entries[0], scanWorkflow(graph));
    writeWidgets(plan.writes, null);
    assert.equal(constant.widgets[0].value, 8);
    assert.deepEqual(valuesOf(sampler), [20, 8, 'er_sde', 'simple']);
    assert.equal(applyReport(plan), 'Set 3 values. Set by hand: CFG 1 on KSampler #2 (it comes from Math #4).');
});

test('a widget that does not take the value is left alone', () => {
    const { graph, pairs } = workflow('a.safetensors');
    const { widgets } = pairs[0].sampler;
    widgets[1].value = 'text';
    widgets[2].options.values = ['euler'];
    widgets[3].options = undefined;
    widgets[0].options = {};
    const plan = planApply(sessionFor(graph).entries[0], scanWorkflow(graph));
    assert.deepEqual(plan.writes.map(write => write.widget.name), ['steps', 'scheduler']);
    assert.equal(plan.manual.length, 2);
    assert.match(plan.manual[1], /Sampler er_sde on KSampler #2 \(its widget does not take this value\)/);
    widgets[0].options = { min: 10, max: 20 };
    assert.equal(planApply(sessionFor(graph).entries[0], scanWorkflow(graph)).manual.length, 3);
    widgets.shift();
    assert.match(shown(sessionFor(graph), graph).entries[0].samplers[0].current, /Steps unknown/);
    const onlyByHand = planApply(sessionFor(graph, { steps: 8 }).entries[0], scanWorkflow(graph));
    assert.match(applyReport(onlyByHand), /^Nothing was set\. Set by hand: Steps 8/);
});

test('a KSampler that two models reach is named before Apply', () => {
    const { graph, pairs } = workflow('a.safetensors', 'x/b.safetensors');
    const merge = node(graph, 'Merge', { inputs: [['a', 'MODEL'], ['b', 'MODEL'], ['c', 'MODEL']], outputs: ['MODEL'] });
    const foreign = node(graph, 'SomeLoader', { outputs: ['MODEL'] });
    link(graph, pairs[0].start, 0, merge, 0);
    link(graph, pairs[1].start, 0, merge, 1);
    link(graph, foreign, 0, merge, 2);
    link(graph, merge, 0, pairs[0].sampler, 0);
    const state = shown(sessionFor(graph), graph);
    assert.deepEqual(state.entries[0].warnings, ['KSampler #2 also gets its model from b.safetensors, SomeLoader #6.']);
    assert.deepEqual(state.notes, ['KSampler #2 gets its model from SomeLoader #6, which can\'t be read here.']);
});

test('a widget that also sets the KSampler of another model is named before Apply', () => {
    const { graph, pairs } = workflow('a.safetensors', 'b.safetensors');
    const constant = node(graph, 'INTConstant', { outputs: ['INT'], widgets: { value: 30 } });
    for (const { sampler } of pairs) link(graph, constant, 0, sampler, sampler.inputs.findIndex(item => item.name === 'steps'));
    const [entry] = shown(sessionFor(graph), graph).entries;
    assert.deepEqual(entry.warnings, ['Apply also changes Steps of KSampler #4, which this model does not feed.']);
});

test('a model without a KSampler and loaders that cannot be read are said', () => {
    const graph = new FakeGraph();
    loader(graph, 'a.safetensors');
    node(graph, 'CheckpointFolderIterator', { outputs: ['MODEL'] });
    const state = shown(sessionFor(graph), graph);
    assert.match(state.entries[0].warnings[0], /feeds no KSampler/);
    assert.equal(state.entries[0].canApply, false);
    assert.match(state.notes[0], /^CheckpointFolderIterator #2: .*on the server/);
});

test('the status before, during and after a lookup', () => {
    const graph = new FakeGraph();
    const session = { entries: [], looked: false, busy: false };
    assert.match(shown(session, graph).status, /Looks up/);
    session.looked = true;
    assert.match(shown(session, graph).status, /No model/);
    const { graph: full } = workflow('a.safetensors');
    const busy = { ...sessionFor(full), busy: true };
    Object.assign(busy.entries[0], { progress: { done: 1, total: 3 }, message: 'x', isError: true });
    const state = shown(busy, full);
    assert.match(state.status, /Looking up/);
    assert.match(state.entries[0].progress, /33%/);
    assert.deepEqual([state.entries[0].canApply, state.entries[0].canRecheck, state.entries[0].isError], [false, false, true]);
    busy.entries[0].progress = { done: 0, total: 0 };
    assert.match(shown(busy, full).entries[0].progress, / 0%/);
    assert.equal(shown(sessionFor(full), full).status, '');
});

test('widgets are written through their callbacks as one change', () => {
    const calls = [];
    const canvas = {
        emitBeforeChange: () => calls.push('before'), emitAfterChange: () => calls.push('after'), setDirty: () => calls.push('dirty'),
    };
    const owner = { pos: [1, 2], onWidgetChanged: (name, value, previous) => calls.push([name, value, previous]) };
    const widget = { name: 'steps', value: 20, callback(...args) { calls.push(args); } };
    const same = { name: 'cfg', value: 1, callback: () => calls.push('same') };
    writeWidgets([{ widget, owner, value: 8 }, { widget: same, owner, value: 1 }], canvas);
    assert.deepEqual(calls, ['before', [8, canvas, owner, [1, 2], undefined], ['steps', 8, 20], 'dirty', 'after']);
    const broken = { name: 'x', value: 1, callback() { throw new Error('broken'); } };
    calls.length = 0;
    assert.throws(() => writeWidgets([{ widget: broken, owner, value: 2 }], canvas), /broken/);
    assert.deepEqual(calls, ['before', 'after']);
    writeWidgets([{ widget: { value: 1 }, owner: {}, value: 2 }], {});
});

const reply = (body, status = 200) => ({ ok: status < 400, status, json: async () => { if (body === null) throw new Error('no JSON'); return body; } });

test('a lookup asks until the file is hashed and sends only the model name', async () => {
    const replies = [reply({ status: 'hashing', done: 1, total: 2 }), reply({ status: 'done', settings: {} })];
    const requests = [];
    const progress = [];
    const answer = await lookUp(async (route, options) => { requests.push([route, options]); return replies.shift(); },
        { model: 'a', recheck: true }, { onProgress: value => progress.push(value), isWanted: () => true, wait: async () => {} });
    assert.equal(answer.status, 'done');
    assert.deepEqual(progress, [{ done: 1, total: 2 }]);
    assert.equal(requests.length, 2);
    assert.deepEqual([requests[0][0], requests[0][1].method, requests[0][1].body], [LOOKUP_ROUTE, 'POST', '{"model":"a","recheck":true}']);
});

test('a lookup nobody waits for stops', async () => {
    const answer = await lookUp(async () => reply({ status: 'hashing', done: 1, total: 2 }),
        { model: 'a', recheck: false }, { onProgress() {}, isWanted: () => false, wait: async () => {} });
    assert.equal(answer, null);
});

test('a refused lookup says why', async () => {
    const run = response => lookUp(async () => response, { model: 'a', recheck: false }, {});
    await assert.rejects(run(reply({ error: 'This model is not in a model folder.' }, 404)), /not in a model folder/);
    await assert.rejects(run(reply(null, 502)), /HTTP 502/);
    await assert.rejects(run(reply(null, 200)), /HTTP 200/);
});
