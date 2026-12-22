import { createButton } from '../ui/core.js';

// Every text goes in with textContent: names and origins come from files and from Civitai.
function textElement(tag, className, text) {
    const element = document.createElement(tag);
    element.className = className;
    element.textContent = text;
    return element;
}

function actionButton(text, action, index, enabled, className = '') {
    const button = createButton(text, className);
    button.dataset.action = action;
    if (index !== undefined) button.dataset.index = index;
    button.disabled = !enabled;
    return button;
}

function settingsTable(rows) {
    const table = document.createElement('table');
    table.className = 'ca-hint-settings';
    for (const row of rows) {
        const line = table.insertRow();
        const label = textElement('th', '', row.label);
        label.scope = 'row';
        const value = textElement('td', 'ca-hint-value', row.value);
        value.dataset.found = row.found;
        line.append(label, value, textElement('td', 'ca-hint-origin', row.origin));
    }
    return table;
}

function entryElement(entry, index) {
    const section = document.createElement('section');
    section.className = 'ca-hint-entry';
    section.setAttribute('aria-label', entry.name);
    section.dataset.outdated = entry.outdated;
    const name = textElement('h3', 'ca-hint-name', entry.name);
    name.title = entry.model;
    section.append(name);
    if (entry.progress) section.append(textElement('p', 'ca-hint-note', entry.progress));
    if (entry.rows.length) section.append(settingsTable(entry.rows));
    for (const sampler of entry.samplers) {
        section.append(textElement('p', 'ca-hint-note', `${sampler.label} now: ${sampler.current}`));
    }
    for (const warning of entry.warnings) section.append(textElement('p', 'ca-hint-warning', warning));
    if (entry.message) {
        const message = textElement('p', 'ca-hint-message', entry.message);
        message.dataset.error = entry.isError;
        section.append(message);
    }
    const actions = document.createElement('div');
    actions.className = 'ca-hint-actions';
    actions.append(
        actionButton('Apply', 'apply', index, entry.canApply, 'ca-primary'),
        actionButton('Check Civitai again', 'recheck', index, entry.canRecheck),
    );
    section.append(actions);
    return section;
}

export function createModelHintView(scope, actions) {
    const element = document.createElement('div');
    element.className = 'ca-tools ca-model-hint';
    const lookup = actionButton('Get settings', 'lookup', undefined, true, 'ca-primary');
    const status = textElement('p', 'ca-hint-status', '');
    status.setAttribute('role', 'status');
    const notes = document.createElement('div');
    const entries = document.createElement('div');
    entries.className = 'ca-hint-entries';
    element.append(lookup, status, entries, notes);

    scope.listen(element, 'click', event => {
        const button = event.target.closest('button[data-action]');
        if (button && !button.disabled) actions[button.dataset.action](Number(button.dataset.index));
    });
    // The canvas would zoom instead of letting the panel scroll.
    scope.listen(element, 'wheel', event => {
        if (element.scrollHeight > element.clientHeight) event.stopPropagation();
    });

    let shown = '';
    return {
        element,
        render(state) {
            const next = JSON.stringify(state);
            if (next === shown) return;
            shown = next;
            const { action, index } = element.contains(document.activeElement) ? document.activeElement.dataset : {};
            lookup.disabled = state.busy;
            status.textContent = state.status;
            status.hidden = !state.status;
            entries.replaceChildren(...state.entries.map(entryElement));
            notes.replaceChildren(...state.notes.map(note => textElement('p', 'ca-hint-note', note)));
            if (index !== undefined) entries.querySelector(`[data-action="${action}"][data-index="${index}"]`)?.focus();
        },
    };
}
