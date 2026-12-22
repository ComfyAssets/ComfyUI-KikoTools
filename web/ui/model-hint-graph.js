// Finds the models of a workflow and the KSamplers they feed. Reads litegraph objects, changes nothing.
//
// The search goes upstream from each KSampler, because an input has one source. A place in the
// workflow is a node plus its path: the subgraph nodes it is inside of, outermost first.

const MUTED = 2;
const BYPASSED = 4;
const MAX_HOPS = 500;
const MODEL = 'MODEL';
const ANY = '*';
const CONTROL_WIDGETS = new Set(['control_after_generate', 'control_before_generate', 'control_filter_list']);
const SAMPLER_TYPES = new Set(['KSampler', 'KSamplerAdvanced']);
const LOADER_WIDGETS = {
    UNETLoader: 'unet_name', CheckpointLoaderSimple: 'ckpt_name', CheckpointLoader: 'ckpt_name',
    UnetLoaderGGUF: 'unet_name', UnetLoaderGGUFAdvanced: 'unet_name',
    LoaderGGUF: 'gguf_name', LoaderGGUFAdvanced: 'gguf_name', GGUFLoaderKJ: 'model_name',
    CheckpointFolderIterator: null, // picks its model on the server
};

export const FIELDS = [
    { id: 'steps', widget: 'steps', label: 'Steps' },
    { id: 'cfg', widget: 'cfg', label: 'CFG' },
    { id: 'sampler', widget: 'sampler_name', label: 'Sampler' },
    { id: 'scheduler', widget: 'scheduler', label: 'Scheduler' },
];

const isActive = node => node.mode !== MUTED && node.mode !== BYPASSED;
const nodesOf = graph => graph?.nodes ?? graph?._nodes ?? [];
const typesOf = type => String(type ?? '').split(',');
const nodeKey = (path, node) => [...path, node].map(item => item.id).join(':');
const labelOf = node => `${node.title || node.type} #${node.id}`;
const widgetNamed = (node, name) => node.widgets?.find(widget => widget.name === name);

function getLink(graph, id) {
    if (id == null) return null;
    if (graph.getLink) return graph.getLink(id) ?? null;
    return (graph.links instanceof Map ? graph.links.get(id) : graph.links?.[id]) ?? null;
}

const accepts = (inputType, type) => {
    const types = typesOf(inputType);
    return types.includes(ANY) || types.some(item => typesOf(type).includes(item));
};

// The input whose value a bypassed node hands to one of its outputs, chosen as ComfyUI does.
function bypassInput(node, slot) {
    const inputs = node.inputs ?? [];
    const type = node.outputs?.[slot]?.type;
    if (type === ANY || !type) return inputs.length > slot ? slot : 0;
    if (inputs[slot] && accepts(inputs[slot].type, type)) return slot;
    const exact = inputs.findIndex(input => input.type === type);
    return exact >= 0 ? exact : inputs.findIndex(input => accepts(input.type, type));
}

// KJNodes: a Get reads the Set of that name in its own graph, else in the closest graph around it.
function findSetter(path, getter) {
    const name = getter.widgets?.[0]?.value;
    if (!name) return null;
    for (let depth = path.length; depth >= 0; depth--) {
        const graph = depth === path.length ? getter.graph : path[depth].graph;
        const node = nodesOf(graph).find(item => item.type === 'SetNode' && item.widgets?.[0]?.value === name);
        if (node) return { path: path.slice(0, depth), node };
    }
    return null;
}

function originOfInput(path, node, index, hops = 0) {
    return originOfLink(path, node.graph, getLink(node.graph, node.inputs?.[index]?.link), hops);
}

// Where a link's value is made: { path, node, slot }, or { path, node, input } for an input of a subgraph
// node that nothing is linked to, or null. Reroutes, Set/Get, bypassed nodes and subgraph borders are passed.
function originOfLink(path, graph, link, hops) {
    if (!link || hops > MAX_HOPS) return null;
    if (graph.inputNode && String(link.origin_id) === String(graph.inputNode.id)) {
        const host = path.at(-1);
        const input = host?.inputs?.[link.origin_slot];
        if (!input) return null;
        const outer = path.slice(0, -1);
        if (input.link == null) return { path: outer, node: host, input };
        return originOfLink(outer, host.graph, getLink(host.graph, input.link), hops + 1);
    }
    const node = graph.getNodeById(link.origin_id);
    return node ? originOfOutput(path, node, link.origin_slot, hops + 1) : null;
}

function originOfOutput(path, node, slot, hops) {
    if (node.mode === MUTED) return null;
    if (node.type === 'GetNode') { // works when bypassed too
        const setter = findSetter(path, node);
        return setter && originOfInput(setter.path, setter.node, 0, hops);
    }
    if (node.mode === BYPASSED) return originOfInput(path, node, bypassInput(node, slot), hops);
    if (node.type === 'SetNode' || node.type === 'Reroute') return originOfInput(path, node, 0, hops);
    if (node.subgraph) {
        const link = getLink(node.subgraph, node.subgraph.outputs?.[slot]?.linkIds?.[0]);
        return originOfLink([...path, node], node.subgraph, link, hops);
    }
    return { path, node, slot };
}

function modelOrigin(path, node, index) {
    const input = node.inputs[index];
    if (input.link == null) return null;
    const origin = originOfInput(path, node, index);
    if (!origin || origin.input) return null;
    const type = origin.node.outputs?.[origin.slot]?.type;
    if (typesOf(input.type).includes(MODEL) || type === MODEL) return origin;
    // From one node of any type to the next: a model only if a loader is found behind it.
    return type === ANY && input.type === ANY ? { ...origin, isGuess: true } : null;
}

// Every node that the MODEL of an origin starts from. More than one after a merge or a switch.
function modelSources(origin, seen = new Set()) {
    const { path, node } = origin;
    const key = nodeKey(path, node);
    if (seen.has(key)) return [];
    seen.add(key);
    if (node.type in LOADER_WIDGETS) return [{ key, label: labelOf(node), known: true }];
    const inputs = node.inputs ?? [];
    const origins = inputs.map((_, index) => modelOrigin(path, node, index)).filter(Boolean);
    if (!origins.length && !inputs.some(input => typesOf(input.type).includes(MODEL))) {
        return origin.isGuess ? [] : [{ key, label: labelOf(node), known: false }];
    }
    return origins.flatMap(item => modelSources(item, seen));
}

// The one value of a Primitive or constant node, or null when the node is anything else.
function constantWidget(node) {
    if (!isActive(node) || node.outputs?.length !== 1 || node.inputs?.some(input => input.link != null)) return null;
    const widgets = node.widgets ?? [];
    // "control after generate" hangs on the value's widget, under a name that depends on the node.
    const controls = new Set(widgets.flatMap(widget => widget.linkedWidgets ?? []));
    const values = widgets.filter(widget => widget.type !== 'button' && !controls.has(widget) && !CONTROL_WIDGETS.has(widget.name));
    return values.length === 1 ? values[0] : null;
}

// The widget that decides a node's value: { widget, owner }, or { linkedTo } when no single widget does.
export function valueSource(path, node, name) {
    const own = { widget: widgetNamed(node, name), owner: node };
    const index = (node.inputs ?? []).findIndex(input => (input.widget?.name ?? input.name) === name);
    if (index < 0 || node.inputs[index].link == null) return own;
    const origin = originOfInput(path, node, index);
    if (!origin) return { linkedTo: 'a node that is off or missing' };
    if (origin.input) {
        const widget = widgetNamed(origin.node, origin.input.widget?.name ?? origin.input.name);
        return widget ? { widget, owner: origin.node } : own;
    }
    const widget = constantWidget(origin.node);
    return widget ? { widget, owner: origin.node } : { linkedTo: labelOf(origin.node) };
}

function* activePlaces(graph, path = []) {
    for (const node of nodesOf(graph)) {
        if (!isActive(node)) continue;
        yield { path, node };
        if (node.subgraph && !path.includes(node)) yield* activePlaces(node.subgraph, [...path, node]);
    }
}

function readLoader(path, node) {
    const loader = { key: nodeKey(path, node), label: labelOf(node), model: null, reason: '' };
    const name = LOADER_WIDGETS[node.type];
    if (!name) {
        return { ...loader, reason: 'It picks its model on the server when the workflow runs, so the model can\'t be read here.' };
    }
    const source = valueSource(path, node, name);
    const model = source.widget?.value;
    if (typeof model === 'string' && model) return { ...loader, model };
    return { ...loader, reason: source.linkedTo ? `Its model comes from ${source.linkedTo} and can't be read here.` : 'No model is selected.' };
}

function readSampler(path, node) {
    const index = (node.inputs ?? []).findIndex(input => input.name === 'model');
    const origin = index < 0 ? null : modelOrigin(path, node, index);
    const fields = Object.fromEntries(FIELDS.map(({ id, widget }) => [id, valueSource(path, node, widget)]));
    return { key: nodeKey(path, node), label: labelOf(node), sources: origin ? modelSources(origin) : [], fields };
}

export function scanWorkflow(rootGraph) {
    const loaders = [];
    const samplers = [];
    for (const { path, node } of activePlaces(rootGraph)) {
        if (node.type in LOADER_WIDGETS) loaders.push(readLoader(path, node));
        else if (SAMPLER_TYPES.has(node.type)) samplers.push(readSampler(path, node));
    }
    return { loaders, samplers };
}
