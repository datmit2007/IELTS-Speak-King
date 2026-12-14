(() => {
    if (location.protocol === 'file:') return;
    const template = document.querySelector('#transcript-card');
    const dialog = document.querySelector('#transcripts');
    const title = document.querySelector('#transcripts-title');
    const list = document.querySelector('#transcript-list');
    const reader = document.querySelector('#transcript-reader');
    const text = document.querySelector('#transcript-text');
    const status = document.querySelector('#transcript-status');
    const save = document.querySelector('#transcript-save');
    const confirm = document.querySelector('#delete-transcript-dialog');
    const check = confirm.querySelector('input');
    const remove = confirm.querySelector('.delete-forever');
    const cancel = confirm.querySelector('.delete-cancel');
    const error = confirm.querySelector('.delete-error');
    const date = new Intl.DateTimeFormat('en', {dateStyle:'medium', timeStyle:'short', timeZone:'Asia/Bangkok'});
    const model = item => item.asr_mode === 'nano' ? 'Cohere Nano' : 'Cohere 2.0';
    const metadata = item => date.format(item.created * 1000) + ' · ' + model(item);
    let current = null;
    let version = 0;

    async function request(path, options) {
        const response = await fetch('/api/transcripts' + path, {cache:'no-store', ...options});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Could not load transcripts.');
        return data;
    }

    function libraryMessage(message) {
        const hint = document.createElement('p');
        hint.className = 'library-empty';
        hint.textContent = message;
        list.replaceChildren(hint);
    }

    function transcriptCard(item) {
        const card = template.content.firstElementChild.cloneNode(true);
        card.title = item.name;
        card.querySelector('strong').textContent = item.name;
        const time = card.querySelector('time');
        time.dateTime = new Date(item.created * 1000).toISOString();
        time.textContent = date.format(item.created * 1000);
        card.querySelector('.library-model').textContent = model(item);
        card.querySelector('.library-preview').textContent = item.preview;
        card.addEventListener('click', () => read(item.id));
        return card;
    }

    async function refresh() {
        const token = ++version;
        try {
            const entries = await request('');
            if (version !== token) return;
            if (entries.length) list.replaceChildren(...entries.map(transcriptCard));
            else libraryMessage('Use Create → Speech to text → Text only to add your first transcript.');
        } catch (failure) {
            if (version === token) libraryMessage(failure.message);
        }
    }

    async function read(id) {
        current = {id};
        title.textContent = 'Transcript';
        reader.hidden = true;
        status.textContent = 'Loading transcript…';
        if (!dialog.open) dialog.showModal();
        try {
            const item = await request('/' + id);
            if (current?.id !== id) return;
            current = item;
            title.textContent = item.name;
            document.querySelector('#transcript-meta').textContent = metadata(item);
            text.textContent = item.text;
            status.textContent = '';
            reader.hidden = false;
            text.scrollTop = 0;
            text.focus({preventScroll:true});
        } catch (failure) {
            if (current?.id === id) status.textContent = failure.message;
        }
    }

    document.querySelector('#transcripts-close').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => {
        current = null;
        text.textContent = '';
    });
    document.querySelector('#transcript-copy').addEventListener('click', async () => {
        try {
            await navigator.clipboard.writeText(current.text);
            status.textContent = 'Text copied.';
        } catch {
            const shortcut = window.webkit?.messageHandlers?.speakKingSaveText ? 'Command+C' : 'Ctrl+C';
            status.textContent = 'Select the transcript and press ' + shortcut + ' to copy.';
        }
    });

    window.chrome?.webview?.addEventListener('message', event => {
        const prefix = 'speak-king:saved:' + current?.id + ':';
        if (typeof event.data !== 'string' || !event.data.startsWith(prefix)) return;
        const result = event.data.slice(prefix.length);
        status.textContent = result === 'ok' ? 'TXT saved.' : result === 'cancel' ? '' : 'Could not save the TXT file.';
    });
    const macSave = window.webkit?.messageHandlers?.speakKingSaveText;
    if (macSave) {
        window.speakKingSavedText = (id, result) => {
            if (id !== current?.id) return;
            status.textContent = result === 'ok' ? 'TXT saved.' : result === 'cancel' ? '' : 'Could not save the TXT file.';
        };
    }
    save.addEventListener('click', async () => {
        status.textContent = '';
        const item = current;
        if (window.speakKingText) {
            window.chrome.webview.postMessage('speak-king:save-text:' + item.id);
            return;
        }
        const suggestedName = item.name.replace(/\.[^.]+$/, '') + '.txt';
        if (macSave) {
            macSave.postMessage({id:item.id, name:suggestedName, text:item.text});
            return;
        }
        const blob = new Blob([item.text], {type:'text/plain;charset=utf-8'});
        try {
            if (window.showSaveFilePicker) {
                const handle = await window.showSaveFilePicker({suggestedName,
                    types:[{description:'Text file', accept:{'text/plain':['.txt']}}]});
                const stream = await handle.createWritable();
                await stream.write(blob);
                await stream.close();
                status.textContent = 'TXT saved.';
            } else {
                const link = document.createElement('a');
                link.href = URL.createObjectURL(blob);
                link.download = suggestedName;
                link.click();
                setTimeout(() => URL.revokeObjectURL(link.href), 30000);
            }
        } catch (failure) {
            if (failure.name !== 'AbortError') status.textContent = 'Could not save the TXT file.';
        }
    });

    document.querySelector('#transcript-delete').addEventListener('click', () => {
        confirm.querySelector('.delete-video-title').textContent = current.name;
        confirm.querySelector('.delete-video-meta').textContent = metadata(current);
        check.checked = false;
        remove.disabled = true;
        error.hidden = true;
        confirm.showModal();
    });
    cancel.addEventListener('click', () => confirm.close());
    check.addEventListener('change', () => { remove.disabled = !check.checked; });
    confirm.addEventListener('cancel', event => { if (check.disabled) event.preventDefault(); });
    remove.addEventListener('click', async () => {
        if (!current || !check.checked || check.disabled) return;
        check.disabled = remove.disabled = cancel.disabled = true;
        remove.textContent = 'Deleting…';
        error.hidden = true;
        try {
            await request('/delete', {method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify({id:current.id, confirmed:true})});
            confirm.close();
            dialog.close();
            const index = Array.from(list.children).indexOf(document.activeElement);
            await refresh();
            if (index >= 0 && document.activeElement === document.body) {
                const cards = list.querySelectorAll('button');
                (cards[index] || cards[index - 1] || document.querySelector('#transcript-heading')).focus({preventScroll:true});
            }
        } catch (failure) {
            error.textContent = failure.message;
            error.hidden = false;
        } finally {
            check.disabled = cancel.disabled = false;
            remove.disabled = !check.checked;
            remove.textContent = 'Delete forever';
        }
    });
    window.addEventListener('listening:transcript', event => {
        refresh();
        if (event.detail) read(event.detail);
    });
    refresh();
})();
