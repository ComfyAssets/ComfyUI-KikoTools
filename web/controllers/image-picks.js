/**
 * The picks of one Local Image Loader node: the image and the ordered refs.
 *
 * The workflow keeps them in the node's properties (kiko_image, kiko_refs) and the server
 * keeps what a run will use. When a workflow opens, its picks are sent to the server; when
 * the server refuses them they stay in the workflow, the panel says so, and the run stops.
 */
export const MAX_REFS = 256;
const ROUTE = '/kiko_local_image_loader';

/** Add the path to the ordered refs list, or remove it when already present. */
export function toggleRef(refs, path) {
    return refs.includes(path) ? refs.filter(ref => ref !== path) : [...refs, path];
}

/** The refs saved in a workflow, without repeats. */
function savedRefs(node) {
    const saved = node.properties?.kiko_refs;
    return Array.isArray(saved) ? [...new Set(saved.filter(path => path && typeof path === 'string'))] : [];
}

/**
 * @param {object} options
 * @param {object} options.node the ComfyUI node
 * @param {(path: string, init?: object) => Promise<Response>} options.fetchApi
 * @param {(response: Response) => Promise<string>} options.describeError
 * @param {() => boolean} options.isClosed whether the node was removed
 * @param {(state: object) => void} options.onChange draws the state
 * @param {(message: string) => void} options.showStatus
 */
export function createPicks({ node, fetchApi, describeError, isClosed, onChange, showStatus }) {
    let state = { refs: [], refsProblem: '', refsRefused: false, image: '', imageProblem: '' };
    const update = change => {
        state = { ...state, ...change };
        onChange(state);
    };
    const remember = (name, value) => {
        node.properties ??= {};
        node.properties[name] = value;
        node.setDirtyCanvas(true);
    };

    async function request(path, init) {
        const response = await fetchApi(`${ROUTE}/${path}`, init);
        if (!response.ok) throw Object.assign(new Error(await describeError(response)), { status: response.status });
        return response;
    }
    // Requests of one kind run one at a time, so the server's last write is the panel's last request.
    const queues = {};
    function inOrder(kind, task) {
        const done = (queues[kind] ?? Promise.resolve()).then(task);
        queues[kind] = done.catch(() => {});
        return done;
    }
    // node.id is read when the request leaves: a node gets its id after it was created.
    const post = (route, body) => inOrder(route, () => request(route, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ node_id: node.id, ...body }),
    }));
    const postRefs = (paths, extra) => post('set_node_refs', { paths, ...extra });
    const postSelection = (type, path, extra) => post('set_node_selection', { type, path, ...extra });

    let refsRequest = 0;
    let confirmedRefs = [];
    let refsRestored = Promise.resolve();
    async function loadSavedRefs() {
        const current = ++refsRequest;
        const paths = savedRefs(node);
        const refs = paths.slice(0, MAX_REFS);
        update({ refs, refsProblem: '', refsRefused: false });
        try {
            await postRefs(refs, { from_workflow: true });
            if (isClosed()) return;
            confirmedRefs = refs;
            if (refs.length < paths.length) showStatus(`Only the first ${MAX_REFS} refs were loaded`);
        } catch (error) {
            if (isClosed() || current !== refsRequest) return;
            const refused = error.status === 403;
            update({ refsProblem: error.message, refsRefused: refused });
            // After a refusal the server stops the runs. Otherwise it may still hold another workflow's refs.
            if (!refused) postRefs([]).catch(() => {});
        }
    }
    const restoreRefs = () => { refsRestored = loadSavedRefs(); };

    /** Change the refs with a function of the current list. */
    async function changeRefs(change) {
        await refsRestored;
        if (isClosed()) return;
        const before = state;
        const next = change(before.refs);
        if (before.refsProblem && next.length) {
            showStatus('The saved refs are kept until they can be loaded. Allow their folder and click ↻, or use Clear refs to start a new list.');
            return;
        }
        if (next.length > MAX_REFS) {
            showStatus(`At most ${MAX_REFS} refs can be picked`);
            return;
        }
        const current = ++refsRequest;
        update({ refs: next, refsProblem: '', refsRefused: false });
        try {
            await postRefs(next);
            if (isClosed()) return;
            confirmedRefs = next;
            if (current === refsRequest) remember('kiko_refs', [...next]);
        } catch (error) {
            if (isClosed() || current !== refsRequest) return;
            showStatus(`Refs not saved: ${error.message}`);
            if (before.refsProblem) {
                update({ refs: before.refs, refsProblem: before.refsProblem, refsRefused: before.refsRefused });
                return;
            }
            // An earlier request may have been confirmed without being saved to the workflow
            update({ refs: confirmedRefs });
            remember('kiko_refs', [...confirmedRefs]);
        }
    }

    let imageRequest = 0;
    let isFromWorkflow = false;
    /** Workflows of older versions do not name their image; the server still has it. */
    async function imageOnServer() {
        const response = await inOrder('set_node_selection', () => request(`get_node_selection?node_id=${encodeURIComponent(node.id)}`));
        const { image, error } = await response.json();
        if (error) throw new Error(error);
        return image;
    }
    async function settleImage(saved) {
        if (isFromWorkflow && saved === undefined) return imageOnServer();
        if (isFromWorkflow && saved) {
            await postSelection('image', saved, { from_workflow: true });
            return saved;
        }
        // A new node starts empty, whatever another workflow left under its id.
        if (!isFromWorkflow) await postSelection('folder', null);
        await postSelection('image', null);
        return '';
    }
    async function restoreImage() {
        const current = ++imageRequest;
        const saved = node.properties?.kiko_image;
        update({ image: (isFromWorkflow && saved) || '', imageProblem: '' });
        try {
            const image = await settleImage(saved);
            if (isClosed() || current !== imageRequest) return;
            // An older workflow without an image stays as it is, so opening it changes nothing.
            if (image !== (saved ?? '') || !isFromWorkflow) remember('kiko_image', image);
            update({ image });
        } catch (error) {
            if (isClosed() || current !== imageRequest) return;
            update({ imageProblem: error.message });
        }
    }

    /** Select an image; a path of null clears it. Throws when the server refuses. */
    async function selectImage(path) {
        const current = ++imageRequest;
        update({ image: path ?? '', imageProblem: '' });
        try {
            await postSelection('image', path);
        } catch (error) {
            if (!isClosed() && current === imageRequest) restoreImage();
            throw error;
        }
        if (!isClosed() && current === imageRequest) remember('kiko_image', path ?? '');
    }

    return {
        get state() { return state; },
        /** Send the picks of a workflow that was opened, or none for a new node. */
        restore(fromWorkflow) {
            isFromWorkflow = fromWorkflow;
            restoreRefs();
            restoreImage();
        },
        /** Try again what could not be loaded. */
        retry() {
            if (state.refsProblem) restoreRefs();
            if (state.imageProblem) restoreImage();
        },
        changeRefs,
        selectImage,
        select: postSelection,
    };
}
