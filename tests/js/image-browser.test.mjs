import test from 'node:test';
import assert from 'node:assert/strict';
import { folderHint, waitingNotice } from '../../web/views/image-browser.js';

test('the panel says which file allows more folders', () => {
    assert.equal(folderHint('ComfyUI/user/kikotools/allowed_folders.txt'), 'Add folders in ComfyUI/user/kikotools/allowed_folders.txt');
});

test('the notice counts the folders an older version saved, and goes away at none', () => {
    assert.equal(waitingNotice(0), '');
    assert.equal(waitingNotice(1), '1 folder saved by an older version is no longer read. That file says how to allow it again.');
    assert.equal(waitingNotice(3), '3 folders saved by an older version are no longer read. That file says how to allow them again.');
});
