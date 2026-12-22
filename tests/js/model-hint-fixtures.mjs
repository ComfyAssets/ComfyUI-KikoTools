// A small stand-in for litegraph's graph: nodes, links, and the borders of a subgraph.
export class FakeGraph {
    constructor(isSubgraph = false) {
        this.nodes = [];
        this.links = new Map();
        this.id = isSubgraph ? 'sub' : 'root';
        if (isSubgraph) {
            this.inputNode = { id: -10 };
            this.outputs = [];
        }
    }

    getLink(id) { return this.links.get(id); }

    getNodeById(id) { return this.nodes.find(node => node.id === id) ?? null; }

    addLink(origin, slot, target, index) {
        const id = this.links.size + 1;
        this.links.set(id, { id, origin_id: origin, origin_slot: slot });
        if (target) target.inputs[index].link = id;
        return id;
    }

    linkFromInput(slot, target, index) { this.addLink(-10, slot, target, index); }

    linkToOutput(origin, slot, index) { this.outputs[index] = { linkIds: [this.addLink(origin.id, slot)] }; }
}

export function node(graph, type, { inputs = [], outputs = [], widgets = {} } = {}) {
    const made = {
        id: graph.nodes.length + 1, type, title: type, mode: 0, graph, pos: [0, 0],
        inputs: inputs.map(([name, kind]) => ({ name, type: kind, link: null })),
        outputs: outputs.map(kind => ({ name: kind, type: kind })),
        widgets: Object.entries(widgets).map(([name, value]) => ({ name, value, options: {} })),
    };
    graph.nodes.push(made);
    return made;
}

export const loader = (graph, model) => node(graph, 'UNETLoader', { outputs: ['MODEL'], widgets: { unet_name: model, weight_dtype: 'default' } });

export function addSampler(graph, type = 'KSampler') {
    const widgets = { steps: 20, cfg: 8, sampler_name: 'euler', scheduler: 'normal' };
    const made = node(graph, type, { inputs: [['model', 'MODEL'], ['positive', 'CONDITIONING']], outputs: ['LATENT'], widgets });
    for (const name of Object.keys(widgets)) made.inputs.push({ name, type: 'x', widget: { name }, link: null });
    const [steps, cfg, sampler, scheduler] = made.widgets;
    steps.options = { min: 1, max: 10000 };
    cfg.options = { min: 0, max: 100 };
    sampler.options = { values: ['euler', 'er_sde'] };
    scheduler.options = { values: () => ['normal', 'simple'] };
    return made;
}

export function link(graph, origin, slot, target, index) { graph.addLink(origin.id, slot, target, index); }
