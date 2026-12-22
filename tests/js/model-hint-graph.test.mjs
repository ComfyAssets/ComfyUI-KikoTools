import test from 'node:test';
import assert from 'node:assert/strict';
import { scanWorkflow, valueSource } from '../../web/ui/model-hint-graph.js';
import { FakeGraph, addSampler, link, loader, node } from './model-hint-fixtures.mjs';

const sources = (scan, index = 0) => scan.samplers[index].sources.map(source => source.label);

test('a loader and the KSampler behind LoRA loaders and a reroute are found', () => {
    const graph = new FakeGraph();
    const start = loader(graph, 'Krea2/a.safetensors');
    const lora = node(graph, 'LoraLoaderModelOnly', { inputs: [['model', 'MODEL']], outputs: ['MODEL'] });
    const reroute = node(graph, 'Reroute', { inputs: [['', '*']], outputs: ['*'] });
    const sampler = addSampler(graph);
    link(graph, start, 0, lora, 0);
    link(graph, lora, 0, reroute, 0);
    link(graph, reroute, 0, sampler, 0);
    const scan = scanWorkflow(graph);
    assert.deepEqual(scan.loaders, [{ key: '1', label: 'UNETLoader #1', model: 'Krea2/a.safetensors', reason: '' }]);
    assert.deepEqual(sources(scan), ['UNETLoader #1']);
    assert.equal(scan.samplers[0].fields.steps.widget.value, 20);
});

test('every supported loader is read by its own widget', () => {
    const graph = new FakeGraph();
    const types = {
        UNETLoader: 'unet_name', CheckpointLoaderSimple: 'ckpt_name', CheckpointLoader: 'ckpt_name', UnetLoaderGGUF: 'unet_name',
        UnetLoaderGGUFAdvanced: 'unet_name', LoaderGGUF: 'gguf_name', LoaderGGUFAdvanced: 'gguf_name', GGUFLoaderKJ: 'model_name',
    };
    for (const [type, name] of Object.entries(types)) node(graph, type, { outputs: ['MODEL'], widgets: { other: 'x', [name]: `${type}.gguf` } });
    assert.deepEqual(scanWorkflow(graph).loaders.map(item => item.model), Object.keys(types).map(type => `${type}.gguf`));
});

test('muted and bypassed loaders and KSamplers are skipped, also inside a subgraph that is off', () => {
    for (const mode of [2, 4]) {
        const graph = new FakeGraph();
        const start = loader(graph, 'a.safetensors');
        const sampler = addSampler(graph);
        link(graph, start, 0, sampler, 0);
        start.mode = mode;
        assert.deepEqual(scanWorkflow(graph).loaders, []);
        assert.deepEqual(sources(scanWorkflow(graph)), []);
        start.mode = 0;
        sampler.mode = mode;
        assert.deepEqual(scanWorkflow(graph).samplers, []);
        const host = node(graph, 'sub', {});
        host.subgraph = new FakeGraph(true);
        loader(host.subgraph, 'b.safetensors');
        assert.equal(scanWorkflow(graph).loaders.length, 2);
        host.mode = mode;
        assert.equal(scanWorkflow(graph).loaders.length, 1);
    }
});

test('a bypassed node passes the model on and a muted one stops it', () => {
    const graph = new FakeGraph();
    const start = loader(graph, 'a.safetensors');
    const middle = node(graph, 'Patch', { inputs: [['clip', 'CLIP'], ['model', 'MODEL']], outputs: ['MODEL'] });
    const sampler = addSampler(graph);
    link(graph, start, 0, middle, 1);
    link(graph, middle, 0, sampler, 0);
    middle.mode = 4;
    assert.deepEqual(sources(scanWorkflow(graph)), ['UNETLoader #1']);
    middle.mode = 2;
    assert.deepEqual(sources(scanWorkflow(graph)), []);
});

test('a bypassed node picks its input like ComfyUI: same slot, exact type, compatible type', () => {
    const run = (inputs, output, linked) => {
        const graph = new FakeGraph();
        const start = loader(graph, 'a.safetensors');
        const middle = node(graph, 'Patch', { inputs, outputs: [output] });
        const sampler = addSampler(graph);
        link(graph, start, 0, middle, linked);
        link(graph, middle, 0, sampler, 0);
        middle.mode = 4;
        return sources(scanWorkflow(graph)).length;
    };
    assert.equal(run([['a', '*'], ['b', 'MODEL']], 'MODEL', 0), 1);
    assert.equal(run([['a', 'CLIP'], ['b', '*'], ['c', 'MODEL']], 'MODEL', 2), 1);
    assert.equal(run([['a', 'CLIP'], ['b', '*'], ['c', 'MODEL']], 'MODEL', 1), 0);
    assert.equal(run([['a', 'CLIP'], ['b', 'MODEL,CLIP']], 'MODEL', 1), 1);
    assert.equal(run([['a', '*'], ['b', '*']], '*', 0), 1);
    assert.equal(run([['a', 'CLIP']], 'MODEL', 0), 0);
});

test('a merge of two models reaches the KSampler from both, a pass-through node of any type from one', () => {
    const graph = new FakeGraph();
    const first = loader(graph, 'a.safetensors');
    const second = loader(graph, 'b.safetensors');
    const merge = node(graph, 'Merge', { inputs: [['model1', 'MODEL'], ['model2', 'MODEL'], ['ratio', 'FLOAT']], outputs: ['MODEL'] });
    const ratio = node(graph, 'PrimitiveFloat', { outputs: ['FLOAT'], widgets: { value: 1 } });
    const purge = node(graph, 'KikoPurgeVRAM', { inputs: [['anything', '*']], outputs: ['*', 'STRING'] });
    const sampler = addSampler(graph);
    link(graph, first, 0, merge, 0);
    link(graph, second, 0, merge, 1);
    link(graph, ratio, 0, merge, 2);
    link(graph, merge, 0, purge, 0);
    link(graph, purge, 0, sampler, 0);
    assert.deepEqual(sources(scanWorkflow(graph)), ['UNETLoader #1', 'UNETLoader #2']);
});

test('a model passes several nodes of any type in a row, and nothing else is taken for one', () => {
    const graph = new FakeGraph();
    const start = loader(graph, 'a.safetensors');
    const pass = () => node(graph, 'KikoPurgeVRAM', { inputs: [['anything', '*'], ['size', 'INT'], ['trigger', '*']], outputs: ['*'] });
    const [first, second, third, other] = [pass(), pass(), pass(), pass()];
    const text = node(graph, 'PrimitiveString', { outputs: ['STRING'], widgets: { value: 'x' } });
    const sampler = addSampler(graph);
    link(graph, start, 0, first, 0);
    link(graph, first, 0, second, 0);
    link(graph, second, 0, third, 0);
    link(graph, third, 0, sampler, 0);
    assert.deepEqual(sources(scanWorkflow(graph)), ['UNETLoader #1']);
    link(graph, text, 0, other, 0);
    link(graph, other, 0, second, 2); // carries a text
    link(graph, loader(graph, 'b.safetensors'), 0, pass(), 0);
    link(graph, graph.nodes.at(-1), 0, second, 1); // a wildcard into a typed input
    assert.deepEqual(sources(scanWorkflow(graph)), ['UNETLoader #1']);
    link(graph, second, 0, first, 0); // a loop, without the loader
    assert.deepEqual(sources(scanWorkflow(graph)), []);
});

test('a loop of links ends', () => {
    const graph = new FakeGraph();
    const a = node(graph, 'Patch', { inputs: [['model', 'MODEL']], outputs: ['MODEL'] });
    const b = node(graph, 'Patch', { inputs: [['model', 'MODEL']], outputs: ['MODEL'] });
    const r = node(graph, 'Reroute', { inputs: [['', '*']], outputs: ['*'] });
    const sampler = addSampler(graph);
    link(graph, a, 0, b, 0);
    link(graph, b, 0, a, 0);
    link(graph, b, 0, sampler, 0);
    assert.deepEqual(sources(scanWorkflow(graph)), []);
    link(graph, r, 0, r, 0);
    link(graph, r, 0, sampler, 0);
    assert.deepEqual(sources(scanWorkflow(graph)), []);
});

test('Set and Get nodes: the closest Set of the name counts, from inside a subgraph too', () => {
    const graph = new FakeGraph();
    const outer = loader(graph, 'outer.safetensors');
    const inner = loader(graph, 'other.safetensors');
    const set = (graph_, name) => node(graph_, 'SetNode', { inputs: [['MODEL', 'MODEL']], outputs: ['*'], widgets: { Constant: name } });
    const get = (graph_, name) => node(graph_, 'GetNode', { outputs: ['MODEL'], widgets: { Constant: name } });
    link(graph, outer, 0, set(graph, 'model'), 0);
    link(graph, inner, 0, set(graph, 'other'), 0);
    const direct = addSampler(graph);
    link(graph, get(graph, 'model'), 0, direct, 0);
    const host = node(graph, 'sub', {});
    host.subgraph = new FakeGraph(true);
    const fromOutside = get(host.subgraph, 'model');
    fromOutside.mode = 4;
    const nested = addSampler(host.subgraph);
    link(host.subgraph, fromOutside, 0, nested, 0);
    assert.deepEqual(scanWorkflow(graph).samplers.map(item => item.sources[0].label), ['UNETLoader #1', 'UNETLoader #1']);
    const own = loader(host.subgraph, 'own.safetensors');
    link(host.subgraph, own, 0, set(host.subgraph, 'model'), 0);
    assert.deepEqual(scanWorkflow(graph).samplers[1].sources.map(item => item.key), [`${host.id}:${own.id}`]);
    fromOutside.widgets[0].value = 'missing';
    assert.deepEqual(scanWorkflow(graph).samplers[1].sources, []);
    fromOutside.widgets[0].value = '';
    assert.deepEqual(scanWorkflow(graph).samplers[1].sources, []);
});

test('the output of a Set node carries the model as well', () => {
    const graph = new FakeGraph();
    const start = loader(graph, 'a.safetensors');
    const set = node(graph, 'SetNode', { inputs: [['MODEL', 'MODEL']], outputs: ['*'], widgets: { Constant: 'm' } });
    const sampler = addSampler(graph);
    link(graph, start, 0, set, 0);
    link(graph, set, 0, sampler, 0);
    assert.deepEqual(sources(scanWorkflow(graph)), ['UNETLoader #1']);
});

test('a model enters and leaves subgraphs, and each use of one subgraph is its own KSampler', () => {
    const graph = new FakeGraph();
    const definition = new FakeGraph(true);
    const sampler = addSampler(definition);
    definition.linkFromInput(0, sampler, 0);
    const first = loader(graph, 'a.safetensors');
    const second = loader(graph, 'b.safetensors');
    for (const start of [first, second]) {
        const host = node(graph, 'sub', { inputs: [['model', 'MODEL']] });
        host.subgraph = definition;
        link(graph, start, 0, host, 0);
    }
    const loading = node(graph, 'sub', { outputs: ['MODEL'] });
    loading.subgraph = new FakeGraph(true);
    const hidden = loader(loading.subgraph, 'c.safetensors');
    loading.subgraph.linkToOutput(hidden, 0, 0);
    const last = addSampler(graph);
    link(graph, loading, 0, last, 0);
    const scan = scanWorkflow(graph);
    assert.deepEqual(scan.samplers.map(item => [item.key, item.sources[0].key]), [
        [`3:${sampler.id}`, '1'], [`4:${sampler.id}`, '2'], [String(last.id), `${loading.id}:${hidden.id}`],
    ]);
});

test('a subgraph input without a link carries no model', () => {
    const graph = new FakeGraph();
    const host = node(graph, 'sub', { inputs: [['model', 'MODEL']] });
    host.subgraph = new FakeGraph(true);
    const sampler = addSampler(host.subgraph);
    host.subgraph.linkFromInput(0, sampler, 0);
    assert.deepEqual(sources(scanWorkflow(graph)), []);
    host.subgraph.linkFromInput(5, sampler, 0); // a slot the outer node does not have
    assert.deepEqual(sources(scanWorkflow(graph)), []);
});

test('loaders that cannot be read say why, and other loaders are named', () => {
    const graph = new FakeGraph();
    node(graph, 'CheckpointFolderIterator', { outputs: ['MODEL'], widgets: { folder: '.' } });
    const picked = loader(graph, 'x.safetensors');
    picked.inputs.push({ name: 'unet_name', type: 'COMBO', widget: { name: 'unet_name' }, link: null });
    const random = node(graph, 'RandomName', { inputs: [['seed', 'INT']], outputs: ['COMBO'], widgets: { a: 'x', b: 'y' } });
    link(graph, random, 0, picked, 0);
    loader(graph, '');
    const unknown = node(graph, 'SomeLoader', { outputs: ['MODEL'] });
    const sampler = addSampler(graph);
    link(graph, unknown, 0, sampler, 0);
    const scan = scanWorkflow(graph);
    assert.match(scan.loaders[0].reason, /on the server/);
    assert.match(scan.loaders[1].reason, /RandomName #3/);
    assert.match(scan.loaders[2].reason, /No model is selected/);
    assert.deepEqual(scan.samplers[0].sources, [{ key: String(unknown.id), label: `SomeLoader #${unknown.id}`, known: false }]);
});

test('a linked value leads to the one widget that decides it', () => {
    const graph = new FakeGraph();
    const sampler = addSampler(graph);
    const steps = sampler.inputs.findIndex(input => input.name === 'steps');
    const constant = node(graph, 'PrimitiveInt', { outputs: ['INT'], widgets: { value: 4, fixed: 'fixed' } });
    constant.widgets[0].linkedWidgets = [constant.widgets[1]];
    link(graph, constant, 0, sampler, steps);
    const read = () => valueSource([], sampler, 'steps');
    assert.deepEqual(read(), { widget: constant.widgets[0], owner: constant });
    constant.mode = 4;
    assert.match(read().linkedTo, /off or missing/);
    constant.mode = 0;
    constant.widgets.push({ name: 'offset', value: 1 });
    assert.deepEqual(read(), { linkedTo: `PrimitiveInt #${constant.id}` });
    constant.widgets.pop();
    constant.outputs.push({ name: 'x', type: 'INT' });
    assert.ok(read().linkedTo);
    const primitive = node(graph, 'PrimitiveNode', { outputs: ['INT'], widgets: { steps: 4, control_after_generate: 'fixed' } });
    link(graph, primitive, 0, sampler, steps);
    assert.equal(read().widget, primitive.widgets[0]);
});

test('a value from a subgraph input is the widget on the subgraph node, or what is linked to it', () => {
    const graph = new FakeGraph();
    const host = node(graph, 'sub', { inputs: [['steps', 'INT']], widgets: { steps: 33 } });
    host.inputs[0].widget = { name: 'steps' };
    host.subgraph = new FakeGraph(true);
    const sampler = addSampler(host.subgraph);
    const steps = sampler.inputs.findIndex(input => input.name === 'steps');
    host.subgraph.linkFromInput(0, sampler, steps);
    const read = () => scanWorkflow(graph).samplers[0].fields.steps;
    assert.deepEqual(read(), { widget: host.widgets[0], owner: host });
    const constant = node(graph, 'INTConstant', { outputs: ['INT'], widgets: { value: 4 } });
    link(graph, constant, 0, host, 0);
    assert.equal(read().widget, constant.widgets[0]);
    host.inputs[0].link = null;
    host.widgets = []; // an input that is no widget: the inner one still counts
    assert.equal(read().owner, sampler);
});

test('older hosts keep links in a map or an object', () => {
    for (const wrap of [links => links, links => Object.fromEntries(links)]) {
        const graph = new FakeGraph();
        const start = loader(graph, 'a.safetensors');
        const sampler = addSampler(graph);
        link(graph, start, 0, sampler, 0);
        const old = { nodes: undefined, _nodes: graph.nodes, links: wrap(graph.links), getNodeById: id => graph.getNodeById(id) };
        for (const item of graph.nodes) item.graph = old;
        assert.deepEqual(sources(scanWorkflow(old)), ['UNETLoader #1']);
    }
});

test('a KSampler without a model input or an empty graph gives nothing', () => {
    const graph = new FakeGraph();
    const sampler = addSampler(graph);
    sampler.inputs = undefined;
    assert.deepEqual(scanWorkflow(graph).samplers[0].sources, []);
    assert.deepEqual(scanWorkflow(null), { loaders: [], samplers: [] });
});
