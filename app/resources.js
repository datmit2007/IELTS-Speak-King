(() => {
    if (location.protocol === 'file:') return;
    const dialog = document.querySelector('#resource-dialog');
    const manage = document.querySelector('#create-resources');
    const list = document.querySelector('#resource-list');
    const cuda = document.querySelector('#resource-cuda');
    const removal = document.querySelector('#resource-delete');
    const confirm = removal.querySelector('input');
    const removeButton = removal.querySelector('.delete-forever');
    const removalError = removal.querySelector('.delete-error');
    const template = document.querySelector('#resource-row');
    const base = document.querySelector('#resource-base');
    const error = document.querySelector('#resource-error');
    const background = document.querySelector('#resource-background');
    const rows = new Map();
    let state;
    let polling;
    let requested = false;
    let refreshing = false;
    let transferRequest = 0;
    let selectedPack;

    const active = () => ['downloading', 'installing', 'removing'].includes(state?.download?.status);
    const actions = {downloading:'Downloading', installing:'Installing', removing:'Removing'};
    const bytes = count => count >= 1e9 ? (count / 1e9).toFixed(2) + ' GB'
        : count >= 1e6 ? (count / 1e6).toFixed(1) + ' MB' : Math.round(count / 1e3) + ' KB';
    function showError(message) {
        error.hidden = !message;
        error.textContent = message;
    }
    async function read(response) {
        if (!response.ok) {
            const data = await response.json().catch(() => ({}));
            throw new Error(data.error || 'Could not connect to the resource manager.');
        }
        return response.json();
    }
    function makeRow(pack) {
        const row = template.content.firstElementChild.cloneNode(true);
        row.querySelector('h3').textContent = pack.name;
        row.querySelector('h3').tabIndex = -1;
        row.querySelector('.resource-description').textContent = pack.description;
        row.querySelector('progress').setAttribute('aria-label', pack.name + ' download progress');
        row.querySelector('.resource-download').addEventListener('click', () => changePack('download', pack.id));
        row.querySelector('.resource-remove').addEventListener('click', () => {
            selectedPack = pack.id;
            confirm.checked = false;
            removeButton.disabled = true;
            removalError.hidden = true;
            removal.querySelector('.delete-video-title').textContent = pack.name;
            removal.querySelector('.delete-video-meta').textContent = pack.id === 'speakers'
                ? 'New transcripts will use regular paragraphs. Saved transcripts and Cohere models stay on this computer.'
                : 'Installed files will be deleted. Saved videos, transcripts and audio stay in your library.';
            removal.showModal();
        });
        (pack.cuda ? cuda : list).append(row);
        rows.set(pack.id, row);
        return row;
    }
    function render() {
        if (!state) return;
        const transfer = state.download;
        const busy = active() || requested;
        manage.dataset.active = String(busy);
        cuda.closest('.resource-group').hidden = !state.packs.some(pack => pack.cuda);
        base.hidden = !state.packs.some(pack => !pack.available && !pack.downloadable);
        base.textContent = 'Some packs in this build have no download source.';
        background.hidden = !busy || transfer?.status === 'removing';
        for (const pack of state.packs) {
            const row = rows.get(pack.id) || makeRow(pack);
            const button = row.querySelector('.resource-download');
            const remove = row.querySelector('.resource-remove');
            const progress = row.querySelector('progress');
            const status = row.querySelector('.resource-state');
            const current = transfer?.id === pack.id ? transfer : null;
            const inProgress = Boolean(current && active());
            const failed = current?.status === 'error' && !pack.available;
            const cached = pack.cached_bytes || 0;
            row.dataset.state = inProgress ? 'working' : pack.available ? 'ready' : failed ? 'error' : 'missing';
            const transferSize = current?.total ? `${bytes(current.received)} / ${bytes(current.total)}` : '';
            const label = inProgress ? current.status === 'downloading'
                ? `${transferSize} · ${current.speed ? bytes(current.speed) + '/s' : 'Waiting for data…'}`
                : (current.step || actions[current.status] + '…') + (transferSize ? ' · ' + transferSize : '')
                : pack.available ? 'Installed' : failed ? current.error
                : cached ? bytes(cached) + ' saved for resume'
                : (pack.partial ? 'Partially installed' : 'Not installed')
                    + (pack.downloadable ? ' · ' + bytes(pack.bytes) + ' to download' : ' · Download unavailable');
            const step = row.querySelector('.resource-step');
            step.hidden = !inProgress || current.status !== 'downloading';
            if (!step.hidden && step.textContent !== current.step) step.textContent = current.step;
            if (status.textContent !== label) status.textContent = label;
            button.hidden = pack.available || inProgress || !pack.downloadable;
            button.disabled = busy;
            button.textContent = cached ? 'Resume download' : failed ? 'Retry' : 'Download';
            button.setAttribute('aria-label', button.textContent + ' ' + pack.name);
            remove.hidden = !pack.removable || inProgress;
            remove.disabled = busy;
            remove.setAttribute('aria-label', 'Remove ' + pack.name);
            progress.hidden = !inProgress;
            if (inProgress && current.status === 'downloading') progress.value = Math.floor(100 * current.received / current.total);
            else progress.removeAttribute('value');
        }
    }
    function apply(data) {
        state = data;
        render();
        window.dispatchEvent(new CustomEvent('listening:resources', {detail:data}));
    }
    function schedule() {
        clearTimeout(polling);
        if (active()) polling = setTimeout(refresh, 1000);
    }
    async function refresh() {
        if (refreshing || requested) return;
        refreshing = true;
        const lastRequest = transferRequest;
        try {
            const data = await fetch('/api/resources', {cache:'no-store'}).then(read);
            if (!requested && lastRequest === transferRequest) apply(data);
        } catch (failure) {
            if (dialog.open) showError(failure.message);
        } finally {
            refreshing = false;
            schedule();
        }
    }
    async function changePack(action, pack) {
        if (active() || requested) return;
        requested = true;
        transferRequest += 1;
        clearTimeout(polling);
        showError('');
        render();
        try {
            apply(await fetch('/api/resources/' + action, {method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify({pack, confirmed:action === 'remove'})}).then(read));
            if (action === 'remove') removal.close();
        } catch (failure) {
            if (action === 'remove') {
                removalError.textContent = failure.message;
                removalError.hidden = false;
            } else showError(failure.message);
        } finally {
            requested = false;
            removeButton.disabled = !confirm.checked;
            render();
            refresh();
        }
    }
    confirm.addEventListener('change', () => { removeButton.disabled = !confirm.checked || requested; });
    removal.querySelector('.delete-cancel').addEventListener('click', () => { if (!requested) removal.close(); });
    removal.addEventListener('cancel', event => { if (requested) event.preventDefault(); });
    removeButton.addEventListener('click', () => {
        if (!confirm.checked) return;
        removeButton.disabled = true;
        removalError.hidden = true;
        changePack('remove', selectedPack);
    });
    document.querySelector('#resource-close').addEventListener('click', () => dialog.close());
    document.addEventListener('click', event => {
        const trigger = event.target.closest('[data-resource-packs], [data-resource-pack]');
        if (!trigger || trigger.disabled) return;
        showError('');
        if (!dialog.open) dialog.showModal();
        const row = rows.get(trigger.dataset.resourcePack);
        if (row) {
            const button = row.querySelector('.resource-download');
            (button.hidden || button.disabled ? row.querySelector('h3') : button).focus();
        }
        refresh();
    });
    window.addEventListener('focus', refresh);
    refresh();
})();
