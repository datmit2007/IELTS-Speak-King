(() => {
    const dialog = document.querySelector('#storage-dialog');
    const status = document.querySelector('#storage-status');
    const items = document.querySelector('#storage-items');
    const projects = document.querySelector('#storage-projects');
    const unfinished = document.querySelector('#storage-unfinished');
    const refresh = document.querySelector('#storage-refresh');
    const clean = document.querySelector('#storage-clean');
    const confirm = document.querySelector('#storage-delete');
    let rows = [];
    let busy = false;
    let confirming = false;

    function size(bytes) {
        if (bytes < 1000) return bytes + ' B';
        if (bytes < 1e6) return (bytes / 1000).toFixed(1) + ' KB';
        if (bytes < 1e9) return (bytes / 1e6).toFixed(1) + ' MB';
        return (bytes / 1e9).toFixed(2) + ' GB';
    }

    function selection() {
        return rows.filter(row => row.input.checked);
    }

    function update() {
        const selected = selection();
        for (const {input} of rows) input.disabled = busy;
        refresh.disabled = busy;
        clean.hidden = confirming;
        clean.disabled = busy || !selected.length;
        confirm.hidden = !confirming;
        confirm.disabled = busy || !selected.length;
    }

    function summarize() {
        const total = selection().reduce((sum, row) => sum + row.group.bytes, 0);
        status.textContent = confirming ? `Permanently delete ${size(total)} of selected files?`
            : rows.length ? `${size(total)} selected` : 'Nothing to clean up.';
        update();
    }

    function render(groups) {
        items.replaceChildren();
        projects.replaceChildren();
        unfinished.hidden = !groups.some(group => group.kind === 'unfinished');
        rows = groups.map(group => {
            const row = document.createElement('label');
            row.className = 'resource-row';
            const choice = document.createElement('span');
            choice.className = 'storage-choice';
            const input = document.createElement('input');
            input.type = 'checkbox';
            input.checked = group.kind !== 'unfinished';
            const title = document.createElement('span');
            title.textContent = group.label;
            choice.append(input, title);
            const bytes = document.createElement('span');
            bytes.className = 'storage-size';
            bytes.textContent = size(group.bytes);
            row.append(choice, bytes);
            (group.kind === 'unfinished' ? projects : items).append(row);
            input.addEventListener('change', () => {
                confirming = false;
                summarize();
            });
            return {group, input};
        });
    }

    async function request(url, options) {
        const response = await fetch(url, options);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error);
        return data;
    }

    async function load(message) {
        busy = true;
        confirming = false;
        render([]);
        update();
        status.textContent = 'Checking storage…';
        try {
            const {groups} = await request('/api/storage');
            render(groups);
            summarize();
            if (message) status.textContent = message + (rows.length ? ' ' + status.textContent : '');
        } catch (error) {
            status.textContent = error.message || 'Could not check storage.';
        } finally {
            busy = false;
            update();
        }
    }

    document.querySelector('#storage-open').addEventListener('click', () => {
        dialog.showModal();
        if (!busy) load();
    });
    document.querySelector('#storage-close').addEventListener('click', () => dialog.close());
    refresh.addEventListener('click', () => load());
    clean.addEventListener('click', () => {
        confirming = true;
        summarize();
        confirm.focus();
    });
    confirm.addEventListener('click', async () => {
        const ids = selection().map(row => row.group.id);
        busy = true;
        update();
        status.textContent = 'Deleting selected files…';
        try {
            const result = await request('/api/storage/cleanup', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ids, confirmed: true})
            });
            await load(`${size(result.bytes)} removed.` + (result.failed ? ` ${result.failed} item(s) could not be deleted.` : ''));
        } catch (error) {
            await load(error.message || 'Could not clean up storage.');
        }
    });
})();
