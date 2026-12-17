import { createButton, createField, createSelect, createSegments, createSlider, createSwitch, mountTheme } from '../ui/core.js';

const SETTINGS_FILE = 'ComfyUI/user/kikotools/allowed_folders.txt';
const FOLDER_MENU_LABEL = '— Allowed folders —';

export const folderHint = file => `Add folders in ${file}`;

/** Say how many folders an older version saved are not allowed, without naming them. */
export function waitingNotice(count) {
    if (!count) return '';
    const folders = count === 1 ? '1 folder saved by an older version is' : `${count} folders saved by an older version are`;
    return `${folders} no longer read. That file says how to allow ${count === 1 ? 'it' : 'them'} again.`;
}

/** Fill the folder menu, the hint and the notice from the server's answer. */
export function showAllowedFolders(element, { folders, settings_file: file, waiting }) {
    const menu = element.querySelector('.kiko-path-presets');
    menu.replaceChildren(new Option(FOLDER_MENU_LABEL, ''), ...folders.map(folder => {
        const option = new Option(folder.split(/[\\/]/).filter(Boolean).pop(), folder);
        option.title = folder;
        return option;
    }));
    element.querySelector('[data-folder-hint]').textContent = folderHint(file);
    const notice = element.querySelector('[data-folder-notice]');
    notice.textContent = waitingNotice(waiting);
    notice.hidden = !waiting;
}

export function createImageBrowser(id, settings, scope) {
    const element = document.createElement('div');
    element.className = 'ca-tools ca-image-browser';
    element.innerHTML = `<div class="kiko-container-wrapper">
        <div class="ca-browser-header"><strong>Local Image Loader</strong><span>ComfyAssets</span></div>
        <div class="ca-folders"><div class="kiko-controls kiko-path-controls"></div><p class="ca-folder-hint" data-folder-hint></p><p class="ca-folder-hint" data-folder-notice role="status" hidden></p></div>
        <div class="ca-directory"><label class="ca-field-label" for="${id}-path">Directory</label><div class="kiko-controls ca-path-row"><div class="kiko-path-input-wrapper"><input id="${id}-path" class="kiko-path-input" type="text" spellcheck="false" placeholder="Enter a directory…"><div class="kiko-autocomplete-dropdown"></div></div></div></div>
        <div class="kiko-controls ca-options"><div class="ca-sort"></div></div>
        <div class="ca-gallery-tools"></div>
        <div class="kiko-status-message" role="status">Loading…</div>
        <div class="kiko-cardholder" data-view="grid"></div>
        <div class="ca-browser-footer"><span data-file-count></span><div class="kiko-pagination"></div></div>
        <div class="ca-refs-bar"><span data-refs-count role="status">Refs: 0</span></div>
        <div class="ca-selection"><span class="ca-field-label">Selected media</span><strong data-selection>No media selected</strong></div>
    </div>`;
    element.querySelector('.ca-refs-bar').append(createButton('Clear refs', 'kiko-clear-refs'));
    const allowed = createSelect([['', FOLDER_MENU_LABEL]], 'kiko-path-presets');
    allowed.setAttribute('aria-label', 'Allowed folders');
    element.querySelector('.kiko-path-controls').append(allowed);
    element.querySelector('[data-folder-hint]').textContent = folderHint(SETTINGS_FILE);
    const up = createButton('↑', 'kiko-up-folder ca-icon-button');
    up.setAttribute('aria-label', 'Parent folder');
    const pathRow = element.querySelector('.ca-path-row');
    pathRow.prepend(up);
    pathRow.append(createButton('Browse', 'kiko-browse ca-primary'));
    element.querySelector('.ca-options').prepend(createSwitch('Hide dot folders', 'kiko-hide-dot-folders', `${id}-hidden`));
    const refresh = createButton('↻', 'kiko-refresh ca-icon-button');
    refresh.setAttribute('aria-label', 'Refresh folder');
    element.querySelector('.ca-sort').append(
        createField('Sort', createSelect([['name', 'Name'], ['date', 'Date'], ['size', 'Size']], 'kiko-sort-by'), `${id}-sort`),
        createField('Order', createSelect([['asc', '↑ Ascending'], ['desc', '↓ Descending']], 'kiko-sort-order'), `${id}-order`), refresh,
    );
    const filter = document.createElement('input');
    filter.type = 'search';
    filter.placeholder = 'Filter this page…';
    filter.className = 'ca-file-filter';
    filter.setAttribute('aria-label', 'Filter this page');
    element.querySelector('.ca-gallery-tools').append(filter, createSegments('Gallery layout', [['grid', 'Grid'], ['list', 'List']], `${id}-view`, scope, value => { element.querySelector('.kiko-cardholder').dataset.view = value; }));
    element.querySelector('.ca-browser-footer').after(createSlider('Thumbnail size', { id: `${id}-thumbnail-size`, min: 128, max: 384, step: 16, value: 224, unit: 'px' }, scope, value => {
        element.style.setProperty('--ca-thumbnail-size', `${value}px`);
    }));
    mountTheme(element, settings, scope);
    return element;
}
