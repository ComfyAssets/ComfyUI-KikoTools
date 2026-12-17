import test from 'node:test';
import assert from 'node:assert/strict';
import { describePicks, folderHint, waitingNotice } from '../../web/views/image-browser.js';

test('the panel says which file allows more folders', () => {
    assert.equal(folderHint('ComfyUI/user/kikotools/allowed_folders.txt'), 'Add folders in ComfyUI/user/kikotools/allowed_folders.txt');
});

test('the notice counts the folders an older version saved, and goes away at none', () => {
    assert.equal(waitingNotice(0), '');
    assert.equal(waitingNotice(1), '1 folder saved by an older version is no longer read. That file says how to allow it again.');
    assert.equal(waitingNotice(3), '3 folders saved by an older version are no longer read. That file says how to allow them again.');
});

const picks = { refs: [], refsProblem: '', refsRefused: false, image: '', imageProblem: '' };

test('the panel names the picks a run uses', () => {
    assert.deepEqual(describePicks(picks), { refs: 'Refs: 0', refsNotice: '', selection: 'No media selected', imageNotice: '' });
    assert.equal(describePicks({ ...picks, image: '/data/set/a.png' }).selection, 'a.png');
    assert.equal(describePicks({ ...picks, image: 'D:\\set\\a.png' }).selection, 'a.png');
    assert.equal(describePicks({ ...picks, image: '/a.png' }, { name: 'clip.mp4' }).selection, 'clip.mp4');
});

test('the panel says why saved picks are not loaded and what to do', () => {
    const refused = describePicks({ refs: ['/x/a.png', '/x/b.png'], refsProblem: 'Not allowed.', refsRefused: true, image: '/x/a.png', imageProblem: 'Not allowed.' });
    assert.equal(refused.refs, 'Refs: 2 (not allowed)');
    assert.match(refused.refsNotice, /Not allowed\. Click ↻ .*Clear refs/);
    assert.equal(refused.selection, 'a.png (not loaded)');
    assert.match(refused.imageNotice, /Not allowed\. Click ↻ .*Clear image/);
    assert.equal(describePicks({ ...picks, refs: ['/a.png'], refsProblem: 'Disk full.' }).refs, 'Refs: 1 (not loaded)');
    assert.equal(describePicks({ ...picks, imageProblem: 'Not allowed.' }).selection, 'Earlier image (not loaded)');
});
