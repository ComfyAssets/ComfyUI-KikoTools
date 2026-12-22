// What Kiko Model Hint shows and what Apply writes, worked out from a scanned workflow. No DOM.

import { FIELDS } from './model-hint-graph.js';

export const LOOKUP_ROUTE = '/kikotools/model_hint/lookup';
const POLL_MS = 500;
const OUT_OF_DATE = 'Out of date: the workflow has changed. Get settings again.';
const NO_SAMPLER = 'This model feeds no KSampler that is on.';

const fileName = model => model.split(/[\\/]/).at(-1);
const joined = items => [...new Set(items)].join(', ');

// One entry per model that can be read, with the loaders that load it.
export function groupByModel(scan) {
    const loaders = new Map();
    for (const { key, model } of scan.loaders) {
        if (model) loaders.set(model, [...(loaders.get(model) ?? []), key]);
    }
    return [...loaders].map(([model, keys]) => ({ model, loaders: keys }));
}

// Whether exactly the loaders that were looked up still load this model.
export function isCurrent(entry, scan) {
    const keys = scan.loaders.filter(loader => loader.model === entry.model).map(loader => loader.key);
    return keys.length === entry.loaders.length && keys.every(key => entry.loaders.includes(key));
}

const samplersOf = (keys, scan) => scan.samplers.filter(sampler => sampler.sources.some(source => keys.includes(source.key)));

// Whether a widget takes the value as it is. A combo does not take a name that is not in its list.
function takes({ widget, owner }, value) {
    if (!widget || typeof widget.value !== typeof value) return false;
    const { values, min, max } = widget.options ?? {};
    const list = typeof values === 'function' ? values(widget, owner) : values;
    if (Array.isArray(list)) return list.includes(value);
    return typeof value !== 'number' || (value >= (min ?? -Infinity) && value <= (max ?? Infinity));
}

// The widgets Apply sets for an entry, and the values that are left to the user.
export function planApply(entry, scan) {
    const writes = new Map();
    const manual = [];
    for (const sampler of samplersOf(entry.loaders, scan)) {
        for (const { id, label } of FIELDS) {
            const value = entry.answer?.settings[id]?.value;
            if (value == null) continue;
            const source = sampler.fields[id];
            if (takes(source, value)) {
                writes.set(source.widget, { ...source, value });
            } else {
                const why = source.linkedTo ? `it comes from ${source.linkedTo}` : 'its widget does not take this value';
                manual.push(`${label} ${value} on ${sampler.label} (${why})`);
            }
        }
    }
    return { writes: [...writes.values()], manual };
}

function sourceName(source, scan) {
    const loader = scan.loaders.find(item => item.key === source.key);
    return loader?.model ? fileName(loader.model) : source.label;
}

// What the user should know before Apply: a KSampler or a widget that another model depends on.
function warningsFor(entry, scan, writes) {
    const samplers = samplersOf(entry.loaders, scan);
    const isOther = source => scan.loaders.find(loader => loader.key === source.key)?.model !== entry.model;
    const warnings = samplers.map(sampler => {
        const others = sampler.sources.filter(isOther).map(source => sourceName(source, scan));
        return others.length ? `${sampler.label} also gets its model from ${joined(others)}.` : '';
    });
    const written = new Set(writes.map(write => write.widget));
    for (const sampler of scan.samplers) {
        if (samplers.includes(sampler)) continue;
        const shared = FIELDS.filter(({ id }) => written.has(sampler.fields[id].widget)).map(field => field.label);
        if (shared.length) warnings.push(`Apply also changes ${joined(shared)} of ${sampler.label}, which this model does not feed.`);
    }
    return warnings.filter(Boolean);
}

function currentValues(sampler) {
    return FIELDS.map(({ id, label }) => {
        const { widget, linkedTo } = sampler.fields[id];
        return `${label} ${linkedTo ? 'linked' : widget?.value ?? 'unknown'}`;
    }).join(' · ');
}

function rowsFor(answer) {
    return FIELDS.map(({ id, label }) => {
        const { value = null, origin = '' } = answer.settings[id] ?? {};
        return { label, value: value === null ? 'not found' : String(value), origin, found: value !== null };
    });
}

function progressText({ done, total }) {
    const percent = total > 0 ? Math.floor((100 * done) / total) : 0;
    return `Reading the model file once to identify it: ${percent}%`;
}

function describeEntry(entry, scan, busy) {
    const current = isCurrent(entry, scan);
    const plan = planApply(entry, scan);
    const samplers = current ? samplersOf(entry.loaders, scan) : [];
    const warnings = current ? warningsFor(entry, scan, plan.writes) : [OUT_OF_DATE];
    if (current && !samplers.length) warnings.push(NO_SAMPLER);
    return {
        model: entry.model,
        name: fileName(entry.model),
        outdated: !current,
        rows: entry.answer ? rowsFor(entry.answer) : [],
        samplers: samplers.map(sampler => ({ label: sampler.label, current: currentValues(sampler) })),
        warnings,
        progress: entry.progress ? progressText(entry.progress) : '',
        message: entry.message ?? '',
        isError: Boolean(entry.isError),
        canApply: current && !busy && plan.writes.length + plan.manual.length > 0,
        canRecheck: current && !busy,
    };
}

function notesFor(scan) {
    const unread = scan.loaders.filter(loader => !loader.model).map(loader => `${loader.label}: ${loader.reason}`);
    const foreign = scan.samplers.flatMap(sampler => sampler.sources.filter(source => !source.known)
        .map(source => `${sampler.label} gets its model from ${source.label}, which can't be read here.`));
    return [...new Set([...unread, ...foreign])];
}

// Everything the panel shows, as plain data.
export function describe(session, scan) {
    const { entries, busy, looked } = session;
    let status = looked ? '' : 'Looks up the suggested settings of each model in this workflow.';
    if (busy) status = 'Looking up…';
    else if (looked && !entries.length) status = 'No model to look up in this workflow.';
    return { busy, status, notes: looked ? notesFor(scan) : [], entries: entries.map(entry => describeEntry(entry, scan, busy)) };
}

export function applyReport({ writes, manual }) {
    const set = writes.length ? `Set ${writes.length} ${writes.length === 1 ? 'value' : 'values'}.` : 'Nothing was set.';
    return manual.length ? `${set} Set by hand: ${manual.join('; ')}.` : set;
}

// Sets the widgets the way a user's edit does, as one step for undo.
export function writeWidgets(writes, canvas) {
    canvas?.emitBeforeChange?.();
    try {
        for (const { widget, owner, value } of writes) {
            const previous = widget.value;
            if (previous === value) continue;
            widget.value = value;
            widget.callback?.(widget.value, canvas, owner, owner.pos, undefined);
            owner.onWidgetChanged?.(widget.name, widget.value, previous, widget);
        }
        canvas?.setDirty?.(true, true);
    } finally {
        canvas?.emitAfterChange?.();
    }
}

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

// Asks the server until the answer is there. While the server reads the file it says how far it is.
export async function lookUp(fetchApi, { model, recheck }, { onProgress, isWanted, wait = pause }) {
    for (;;) {
        const response = await fetchApi(LOOKUP_ROUTE, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model, recheck }),
        });
        const answer = await response.json().catch(() => null);
        if (!response.ok || !answer) throw new Error(answer?.error || `The lookup failed (HTTP ${response.status}).`);
        if (answer.status === 'done') return answer;
        onProgress({ done: answer.done, total: answer.total });
        await wait(POLL_MS);
        if (!isWanted()) return null;
    }
}
