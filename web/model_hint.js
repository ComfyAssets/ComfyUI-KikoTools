import { app } from '../../scripts/app.js';
import { api } from '../../scripts/api.js';
import { createScope, mountTheme } from './ui/core.js';
import { scanWorkflow } from './ui/model-hint-graph.js';
import { applyReport, describe, groupByModel, isCurrent, lookUp, planApply, writeWidgets } from './ui/model-hint.js';
import { createModelHintView } from './views/model-hint.js';

const NODE_NAME = 'KikoModelHint';
const NODE_SIZE = [400, 420];
const MIN_PANEL_HEIGHT = 200;
const REFRESH_MS = 1000;

// Results per workflow and node, for this page only. Undo and switching workflows build new node objects.
const sessions = new Map();
const newSession = () => ({ entries: [], looked: false, busy: false, render: null });
const rootGraph = () => app.rootGraph ?? app.graph;

function sessionOf(node) {
    const key = `${rootGraph().id}:${node.graph.id}:${node.id}`;
    if (!sessions.has(key)) sessions.set(key, newSession());
    return sessions.get(key);
}

// The panel can be rebuilt while the server works, so results go to the session, not to the node.
async function lookUpEntry(session, entry, recheck) {
    Object.assign(entry, { message: '', isError: false });
    try {
        const answer = await lookUp((route, options) => api.fetchApi(route, options), { model: entry.model, recheck }, {
            onProgress(progress) {
                entry.progress = progress;
                session.render?.();
            },
            isWanted: () => Boolean(session.render),
        });
        if (answer) Object.assign(entry, { answer, message: answer.message });
        else entry.message = 'Stopped.';
    } catch (error) {
        Object.assign(entry, { message: error.message, isError: true });
    }
    entry.progress = null;
}

async function runLookups(session, entries, recheck) {
    session.busy = true;
    session.render?.();
    try {
        for (const entry of entries) {
            if (!session.render) break;
            await lookUpEntry(session, entry, recheck);
            session.render?.();
        }
    } finally {
        session.busy = false;
        session.render?.();
    }
}

// What the buttons do. `attach` gives the node's session, or null before the node is in a workflow.
function createActions(attach, refresh) {
    const idleEntry = (session, index) => (session && !session.busy ? session.entries[index] : null);
    return {
        lookup() {
            const session = attach();
            if (!session || session.busy) return;
            session.entries = groupByModel(scanWorkflow(rootGraph()));
            session.looked = true;
            runLookups(session, session.entries, false);
        },
        recheck(index) {
            const session = attach();
            const entry = idleEntry(session, index);
            if (entry && isCurrent(entry, scanWorkflow(rootGraph()))) runLookups(session, [entry], true);
            else refresh();
        },
        apply(index) {
            const entry = idleEntry(attach(), index);
            const scan = scanWorkflow(rootGraph());
            if (entry && isCurrent(entry, scan)) {
                const plan = planApply(entry, scan);
                Object.assign(entry, { message: applyReport(plan), isError: false });
                writeWidgets(plan.writes, app.canvas);
            }
            refresh();
        },
    };
}

// Ties the panel to the node's life in the workflow.
function followNode(node, scope, { attach, refresh, detach }) {
    // Nothing tells a node about edits elsewhere in the workflow, so look once a second.
    const timer = setInterval(refresh, REFRESH_MS);
    scope.cleanup(() => clearInterval(timer));
    const { onAdded, onRemoved } = node;
    node.onAdded = function () {
        const result = onAdded?.apply(this, arguments);
        attach(); // at once, so that a lookup that is under way keeps its panel
        setTimeout(refresh);
        return result;
    };
    node.onRemoved = function () {
        detach();
        scope.dispose();
        return onRemoved?.apply(this, arguments);
    };
}

function mountHint(node) {
    const scope = createScope();
    let session = null;

    function detach() {
        if (session?.render === refresh) session.render = null;
    }

    // The node has no id and no graph until it was added, so the session is looked up late.
    function attach() {
        if (!node.graph || String(node.id) === '-1') return null;
        const own = sessionOf(node);
        if (session !== own) detach();
        session = own;
        session.render = refresh;
        return session;
    }

    function refresh() {
        if (!scope.signal.aborted && attach()) view.render(describe(session, scanWorkflow(rootGraph())));
    }

    const view = createModelHintView(scope, createActions(attach, refresh));
    node.isVirtualNode = true; // left out of the queued prompt
    node.addDOMWidget('model_hint', 'div', view.element, {
        serialize: false, hideOnZoom: false, getMinHeight: () => MIN_PANEL_HEIGHT,
    });
    node.setSize([...NODE_SIZE]);
    mountTheme(view.element, app.ui.settings, scope);
    scope.cleanup(() => view.element.remove());
    followNode(node, scope, { attach, refresh, detach });
    view.render(describe(newSession(), { loaders: [], samplers: [] }));
}

app.registerExtension({
    name: 'comfyassets.ModelHint',
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_NAME) return;
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);
            mountHint(this);
            return result;
        };
    },
});
