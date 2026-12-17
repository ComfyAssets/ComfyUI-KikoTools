import test from 'node:test';
import assert from 'node:assert/strict';
import { createPicks, MAX_REFS, toggleRef } from '../../web/controllers/image-picks.js';

const settle = () => new Promise(resolve => setImmediate(resolve));
const ok = (body = {}) => ({ ok: true, status: 200, json: async () => body });
const fail = (status, error) => ({ ok: false, status, error });

/** A panel with a server that answers from `answer(path, body)`; a Promise holds the answer back. */
function panel({ properties = {}, answer = () => undefined } = {}) {
    const node = { id: 7, properties, setDirtyCanvas() {} };
    const seen = { sent: [], statuses: [], states: [], closed: false };
    const options = { answer };
    const picks = createPicks({
        node,
        async fetchApi(path, init) {
            const route = path.replace('/kiko_local_image_loader/', '');
            const body = init ? JSON.parse(init.body) : null;
            seen.sent.push([route, body]);
            return await options.answer(route, body) ?? ok({ image: '', error: '' });
        },
        describeError: async response => response.error,
        isClosed: () => seen.closed,
        onChange: state => seen.states.push(state),
        showStatus: message => seen.statuses.push(message),
    });
    const bodies = route => seen.sent.filter(([name]) => name === route).map(([, body]) => body);
    return { node, picks, seen, options, refs: () => bodies('set_node_refs'), selections: () => bodies('set_node_selection') };
}
const refuse = (...paths) => (route, body) => {
    const used = body?.paths ?? [body?.path];
    return used.some(path => paths.includes(path)) ? fail(403, 'Not allowed.') : undefined;
};

test('toggleRef appends new paths in order and removes existing ones without mutating the list', () => {
    const first = ['a.png'];
    assert.deepEqual(toggleRef(first, 'b.png'), ['a.png', 'b.png']);
    assert.deepEqual(toggleRef(['a.png', 'b.png'], 'a.png'), ['b.png']);
    assert.deepEqual(first, ['a.png']);
    assert.equal(MAX_REFS, 256);
});

test('a new node clears what another workflow left under its id', async () => {
    const { node, picks, refs, selections } = panel();
    picks.restore(false);
    await settle();
    assert.deepEqual(refs(), [{ node_id: 7, paths: [], from_workflow: true }]);
    assert.deepEqual(selections(), [{ node_id: 7, type: 'folder', path: null }, { node_id: 7, type: 'image', path: null }]);
    assert.equal(node.properties.kiko_image, '');
});

test('a workflow sends its picks, and one without an image clears the stored one', async () => {
    const first = panel({ properties: { kiko_image: '/a.png', kiko_refs: ['/r.png', '/r.png', '', 5] } });
    first.picks.restore(true);
    await settle();
    assert.deepEqual(first.refs(), [{ node_id: 7, paths: ['/r.png'], from_workflow: true }]);
    assert.deepEqual(first.selections(), [{ node_id: 7, type: 'image', path: '/a.png', from_workflow: true }]);
    assert.equal(first.picks.state.image, '/a.png');

    const second = panel({ properties: { kiko_image: '' } });
    second.picks.restore(true);
    await settle();
    assert.deepEqual(second.selections(), [{ node_id: 7, type: 'image', path: null }]);
});

test('a workflow of an older version takes over the image the server has', async () => {
    let stored = { image: '/old.png', error: '' };
    const { node, picks, options, seen } = panel({ answer: route => route.startsWith('get_node_selection') ? ok(stored) : undefined });
    picks.restore(true);
    await settle();
    assert.ok(seen.sent.some(([route]) => route === 'get_node_selection?node_id=7'));
    assert.equal(picks.state.image, '/old.png');
    assert.equal(node.properties.kiko_image, '/old.png');

    stored = { image: '', error: 'Not allowed.' };
    const blocked = panel({ answer: options.answer });
    blocked.picks.restore(true);
    await settle();
    assert.equal(blocked.picks.state.imageProblem, 'Not allowed.');
    assert.equal('kiko_image' in blocked.node.properties, false);
    await blocked.picks.selectImage(null);
    assert.deepEqual(blocked.selections(), [{ node_id: 7, type: 'image', path: null }]);
    assert.equal(blocked.picks.state.imageProblem, '');
    assert.equal(blocked.node.properties.kiko_image, '');
});

test('a saved image that is not allowed stays in the workflow and loads after a retry', async () => {
    const { node, picks, options } = panel({ properties: { kiko_image: '/x.png' }, answer: refuse('/x.png') });
    picks.restore(true);
    await settle();
    assert.deepEqual([picks.state.image, picks.state.imageProblem], ['/x.png', 'Not allowed.']);
    assert.equal(node.properties.kiko_image, '/x.png');
    options.answer = () => undefined;
    picks.retry();
    await settle();
    assert.deepEqual([picks.state.image, picks.state.imageProblem], ['/x.png', '']);
});

test('a click that fails goes back to the saved image', async () => {
    const { node, picks } = panel({ properties: { kiko_image: '/a.png' }, answer: refuse('/x.png') });
    picks.restore(true);
    await settle();
    await assert.rejects(picks.selectImage('/x.png'), /Not allowed/);
    await settle();
    assert.equal(picks.state.image, '/a.png');
    assert.equal(node.properties.kiko_image, '/a.png');
    await picks.selectImage('/b.png');
    assert.equal(node.properties.kiko_image, '/b.png');
});

/** What the server holds after the requests so far; `fail` refuses a request before it is stored. */
function server() {
    const held = { image: '/stale.png', folder: '/stale' };
    const rules = { fail: () => undefined };
    const answer = (route, body) => {
        if (route !== 'set_node_selection') return undefined;
        const failure = rules.fail(body);
        if (!failure) held[body.type] = body.path;
        return failure;
    };
    return { held, rules, answer };
}

for (const status of [403, 500]) {
test(`a second click that fails with ${status} keeps the image and the folder of a new node`, async () => {
    const { held, rules, answer } = server();
    const { node, picks } = panel({ answer });
    picks.restore(false);
    await settle();
    await picks.select('folder', '/bulk');
    await picks.selectImage('/bulk/0.png');
    let failures = 1;
    rules.fail = body => body.path === '/bulk/1.png' && failures-- > 0 ? fail(status, 'No.') : undefined;
    await assert.rejects(picks.selectImage('/bulk/1.png'), /No\./);
    await settle();
    assert.deepEqual(held, { image: '/bulk/0.png', folder: '/bulk' });
    assert.deepEqual([picks.state.image, picks.state.imageProblem, node.properties.kiko_image], ['/bulk/0.png', '', '/bulk/0.png']);
});
}

test('the refresh button does not reset a new node again', async () => {
    const { held, rules, answer } = server();
    const { picks, node } = panel({ answer });
    rules.fail = () => fail(500, 'Disk full.');
    picks.restore(false);
    await settle();
    assert.equal(picks.state.imageProblem, 'Disk full.');
    rules.fail = () => undefined;
    await picks.select('folder', '/bulk');
    picks.retry();
    await settle();
    assert.deepEqual(held, { image: null, folder: '/bulk' });
    assert.deepEqual([picks.state.imageProblem, node.properties.kiko_image], ['', '']);
});

test('a click right after a new node was made is not overwritten by its reset', async () => {
    const { held, answer } = server();
    const { picks } = panel({ answer });
    picks.restore(false);
    await Promise.all([picks.select('folder', '/bulk'), picks.selectImage('/bulk/0.png')]);
    await settle();
    assert.deepEqual(held, { image: '/bulk/0.png', folder: '/bulk' });
});

test('a failed click goes back to the last image the server confirmed', async () => {
    const { held, rules, answer } = server();
    const { node, picks } = panel({ answer });
    picks.restore(false);
    await settle();
    rules.fail = body => body.path === '/c.png' ? fail(403, 'No.') : undefined;
    const second = picks.selectImage('/b.png');
    await assert.rejects(picks.selectImage('/c.png'));
    await second;
    assert.equal(held.image, '/b.png');
    assert.deepEqual([picks.state.image, node.properties.kiko_image], ['/b.png', '/b.png']);
});

test('a refused click keeps the notice about a saved image that is not allowed', async () => {
    const { node, picks } = panel({ properties: { kiko_image: '/x.png' }, answer: refuse('/x.png', '/y.png') });
    picks.restore(true);
    await settle();
    await assert.rejects(picks.selectImage('/y.png'));
    await settle();
    assert.deepEqual([picks.state.image, picks.state.imageProblem], ['/x.png', 'Not allowed.']);
    assert.equal(node.properties.kiko_image, '/x.png');
});

test('when the server cannot be reached, the panel says that the image is not loaded', async () => {
    const { picks, options } = panel({ properties: { kiko_image: '/a.png' } });
    picks.restore(true);
    await settle();
    options.answer = () => { throw new Error('offline'); };
    await assert.rejects(picks.selectImage('/b.png'), /offline/);
    await settle();
    assert.deepEqual([picks.state.image, picks.state.imageProblem], ['/a.png', 'offline']);
    options.answer = () => undefined;
    picks.retry();
    await settle();
    assert.deepEqual([picks.state.image, picks.state.imageProblem], ['/a.png', '']);
});

test('a click during the restore wins over its late answer', async () => {
    let release;
    const { node, picks } = panel({ properties: { kiko_image: '/x.png' }, answer: (route, body) => body?.path === '/x.png' ? new Promise(resolve => { release = () => resolve(fail(403, 'Not allowed.')); }) : undefined });
    picks.restore(true);
    const clicked = picks.selectImage('/b.png');
    await settle();
    release();
    await clicked;
    assert.deepEqual([picks.state.image, picks.state.imageProblem], ['/b.png', '']);
    assert.equal(node.properties.kiko_image, '/b.png');
});

test('saved refs that are not allowed are kept, not cleared, and load after a retry', async () => {
    const saved = ['/x.png', '/a.png'];
    const { node, picks, refs, seen, options } = panel({ properties: { kiko_refs: saved }, answer: refuse('/x.png') });
    picks.restore(true);
    await settle();
    assert.deepEqual(refs(), [{ node_id: 7, paths: saved, from_workflow: true }]);
    assert.deepEqual([picks.state.refs, picks.state.refsProblem, picks.state.refsRefused], [saved, 'Not allowed.', true]);

    await picks.changeRefs(current => toggleRef(current, '/new.png'));
    assert.equal(refs().length, 1);
    assert.match(seen.statuses.at(-1), /kept until they can be loaded/);
    assert.deepEqual(node.properties.kiko_refs, saved);

    options.answer = () => undefined;
    picks.retry();
    await picks.changeRefs(current => toggleRef(current, '/new.png'));
    assert.deepEqual(node.properties.kiko_refs, [...saved, '/new.png']);
    assert.equal(picks.state.refsProblem, '');
});

test('a ref picked before the saved refs were refused does not replace them', async () => {
    const { node, picks } = panel({ properties: { kiko_refs: ['/x.png'] }, answer: refuse('/x.png') });
    picks.restore(true);
    await picks.changeRefs(current => toggleRef(current, '/new.png'));
    assert.deepEqual(node.properties.kiko_refs, ['/x.png']);
    assert.deepEqual(picks.state.refs, ['/x.png']);
});

test('clearing is the way to give up saved refs, and a failed clear keeps them', async () => {
    const { node, picks, options } = panel({ properties: { kiko_refs: ['/x.png'] }, answer: refuse('/x.png') });
    picks.restore(true);
    await settle();
    options.answer = () => fail(500, 'Disk full.');
    await picks.changeRefs(() => []);
    assert.deepEqual([picks.state.refs, picks.state.refsProblem, node.properties.kiko_refs], [['/x.png'], 'Not allowed.', ['/x.png']]);
    options.answer = () => undefined;
    await picks.changeRefs(() => []);
    assert.deepEqual([picks.state.refs, picks.state.refsProblem, node.properties.kiko_refs], [[], '', []]);
});

test('saved refs that fail for another reason are kept too, and the server is emptied', async () => {
    const { node, picks, refs } = panel({ properties: { kiko_refs: ['/a.png'] }, answer: (route, body) => body?.paths?.length ? fail(500, 'Disk full.') : undefined });
    picks.restore(true);
    await settle();
    assert.deepEqual(refs().at(-1), { node_id: 7, paths: [] });
    assert.deepEqual([picks.state.refs, picks.state.refsProblem, picks.state.refsRefused], [['/a.png'], 'Disk full.', false]);
    assert.deepEqual(node.properties.kiko_refs, ['/a.png']);
});

test('a removed node changes nothing any more', async () => {
    const { node, picks, seen } = panel({ properties: { kiko_refs: ['/x.png'], kiko_image: '/x.png' }, answer: refuse('/x.png') });
    picks.restore(true);
    seen.closed = true;
    const before = seen.states.length;
    await settle();
    await picks.changeRefs(() => []);
    await assert.rejects(picks.selectImage('/x.png'));
    assert.equal(seen.states.length, before + 1);
    assert.deepEqual(node.properties, { kiko_refs: ['/x.png'], kiko_image: '/x.png' });
});
