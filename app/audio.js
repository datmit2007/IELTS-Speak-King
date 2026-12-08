(() => {
    if (location.protocol === 'file:') return;
    const days = document.querySelector('#audio-days');
    const page = document.querySelector('#audio-page');
    const sentences = document.querySelector('#audio-sentences');
    const error = document.querySelector('#audio-library-error');
    const deleteDialog = document.querySelector('#delete-audio-dialog');
    const deleteCheck = deleteDialog.querySelector('input');
    const deleteCancel = deleteDialog.querySelector('.delete-cancel');
    const deleteConfirm = deleteDialog.querySelector('.delete-forever');
    const deleteError = deleteDialog.querySelector('.delete-error');
    let selected = null;
    let deleting = false;
    let currentDay = '';
    let requestVersion = 0;
    const dayLabel = day => new Intl.DateTimeFormat('en', {dateStyle:'long', timeZone:'UTC'}).format(new Date(day + 'T12:00:00Z'));
    const audioRoute = () => new URLSearchParams(location.hash.slice(1));
    async function get(url) {
        const response = await fetch(url, {cache:'no-store'});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Could not load your audio.');
        return data;
    }
    function element(tag, className, text) {
        const node = document.createElement(tag);
        node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }
    function openDelete(item, audio) {
        selected = {item, audio};
        deleteDialog.querySelector('.delete-video-title').textContent = item.text;
        deleteDialog.querySelector('.delete-video-meta').textContent = item.model_name + ' · ' + dayLabel(item.date);
        deleteError.hidden = true;
        deleteCheck.checked = false;
        deleteConfirm.disabled = true;
        deleteDialog.showModal();
    }
    deleteCheck.addEventListener('change', () => { deleteConfirm.disabled = !deleteCheck.checked || deleting; });
    deleteCancel.addEventListener('click', () => deleteDialog.close());
    deleteDialog.addEventListener('cancel', event => { if (deleting) event.preventDefault(); });
    deleteConfirm.addEventListener('click', async () => {
        if (!selected || !deleteCheck.checked || deleting) return;
        const {item, audio} = selected;
        deleting = true;
        deleteCheck.disabled = deleteCancel.disabled = deleteConfirm.disabled = true;
        deleteConfirm.textContent = 'Deleting…';
        deleteError.hidden = true;
        audio.pause();
        // Release any active media request before deleting the WAV on Windows.
        audio.removeAttribute('src');
        audio.load();
        try {
            const response = await fetch('/api/audio/delete', {
                method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify({day:item.date, id:item.id, confirmed:true}),
            });
            const result = await response.json();
            if (!response.ok) throw new Error(result.error || 'Could not delete this audio.');
            document.getElementById('clip-' + item.id)?.remove();
            const params = audioRoute();
            if (params.get('clip') === item.id) {
                params.delete('clip');
                history.replaceState(null, '', '#' + params);
            }
            deleteDialog.close();
            if (!page.hidden) (sentences.querySelector('.audio-options summary') || page.querySelector('.home-link'))?.focus({preventScroll:true});
            window.dispatchEvent(new CustomEvent('listening:audio-deleted', {detail:item.id}));
            await refresh();
        } catch (failure) {
            audio.src = item.url;
            deleteError.textContent = failure.message;
            deleteError.hidden = false;
        } finally {
            deleting = false;
            deleteCheck.disabled = deleteCancel.disabled = false;
            deleteConfirm.disabled = !deleteCheck.checked;
            deleteConfirm.textContent = 'Delete forever';
        }
    });
    function audioOptions(audio, item) {
        const disclosure = element('details', 'audio-options');
        const trigger = document.createElement('summary');
        trigger.setAttribute('aria-label', 'Audio settings');
        trigger.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="2.5" fill="#222"/><circle cx="15" cy="17" r="2.5" fill="#222"/></svg>';
        const panel = element('div', 'audio-options-panel');
        const actions = document.createElement('div');
        const download = element('a', '', 'Download audio');
        download.href = item.url;
        download.download = '';
        const openSpeed = element('button', '', 'Playback speed');
        openSpeed.type = 'button';
        const currentSpeed = element('span', 'audio-options-value', 'Normal');
        openSpeed.append(currentSpeed);
        const remove = element('button', 'audio-option-delete', 'Delete audio…');
        remove.type = 'button';
        remove.addEventListener('click', () => {
            disclosure.open = false;
            trigger.focus();
            openDelete(item, audio);
        });
        actions.append(download, openSpeed, remove);
        const speeds = document.createElement('div');
        speeds.hidden = true;
        const back = element('button', '', '‹ Playback speed');
        back.type = 'button';
        speeds.append(back);
        const label = rate => rate === 1 ? 'Normal' : rate + '×';
        const choices = [.5, .75, 1, 1.25, 1.5, 2].map(rate => {
            const option = element('button', '', label(rate));
            option.type = 'button';
            option.addEventListener('click', () => {
                audio.playbackRate = rate;
                disclosure.open = false;
                trigger.focus();
            });
            speeds.append(option);
            return {rate, option};
        });
        function syncSpeed() {
            currentSpeed.textContent = label(audio.playbackRate);
            for (const {rate, option} of choices) option.setAttribute('aria-pressed', String(rate === audio.playbackRate));
        }
        audio.addEventListener('ratechange', syncSpeed);
        syncSpeed();
        openSpeed.addEventListener('click', () => {
            actions.hidden = true;
            speeds.hidden = false;
            (speeds.querySelector('[aria-pressed="true"]') || back).focus();
        });
        function showActions() {
            speeds.hidden = true;
            actions.hidden = false;
        }
        back.addEventListener('click', () => {
            showActions();
            openSpeed.focus();
        });
        disclosure.addEventListener('toggle', () => {
            if (!disclosure.open) showActions();
        });
        download.addEventListener('click', () => {
            disclosure.open = false;
            trigger.focus();
        });
        disclosure.addEventListener('keydown', event => {
            if (event.key !== 'Escape' || !disclosure.open) return;
            event.preventDefault();
            disclosure.open = false;
            trigger.focus();
        });
        panel.append(actions, speeds);
        disclosure.append(trigger, panel);
        return disclosure;
    }
    async function refresh() {
        try {
            const groups = await get('/api/audio');
            const cards = groups.map(group => {
                const card = element('a', 'audio-day-card');
                card.href = '#audio=' + group.date;
                card.append(element('span', 'audio-symbol', '♫'), element('strong', '', dayLabel(group.date)),
                    element('span', 'library-meta', group.count + (group.count === 1 ? ' sentence' : ' sentences')),
                    element('span', 'audio-day-models', group.models.join(' · ')), element('p', 'audio-preview', group.preview));
                return card;
            });
            days.replaceChildren(...cards);
            if (!cards.length) days.append(element('p', 'library-empty', 'Use Create → Text to speech to add your first sentences.'));
            if (audioRoute().has('audio')) await route();
        } catch (error) {
            days.replaceChildren(element('p', 'library-empty', 'Open the local app to browse your audio.'));
        }
    }
    function sentenceCard(item) {
        const card = element('article', 'audio-sentence');
        card.id = 'clip-' + item.id;
        const heading = element('div', 'audio-sentence-heading');
        const model = element('span', 'audio-model-badge', item.model_name);
        const labels = element('div', 'audio-source-labels');
        labels.append(model);
        if (item.voice_design) model.title = item.voice_design.preset + ': ' + item.voice_design.instruction;
        if (item.voice_design) labels.append(element('span', 'audio-preset-badge', item.voice_design.preset === 'Custom' ? 'Custom voice' : item.voice_design.preset));
        if (item.reference_voice?.name) labels.append(element('span', 'audio-preset-badge', item.reference_voice.name));
        const time = element('time', 'library-meta', new Intl.DateTimeFormat('en', {hour:'2-digit', minute:'2-digit', timeZone:'Asia/Bangkok'}).format(new Date(item.created_at)));
        time.dateTime = item.created_at;
        heading.append(labels, time);
        const text = element('p', 'audio-text', item.text);
        const audio = document.createElement('audio');
        audio.controls = true;
        audio.setAttribute('controlslist', 'nodownload noplaybackrate noremoteplayback');
        audio.preload = 'none';
        audio.src = item.url;
        audio.setAttribute('aria-label', item.model_name + ': ' + item.text);
        audio.addEventListener('play', () => {
            for (const other of sentences.querySelectorAll('audio')) if (other !== audio) other.pause();
        });
        audio.addEventListener('error', () => {
            if (!card.querySelector('.audio-playback-error')) card.append(element('p', 'audio-playback-error', 'Audio could not be loaded. Reopen the local app and try again.'));
        });
        const controls = element('div', 'audio-controls');
        controls.append(audio, audioOptions(audio, item));
        card.append(heading, text, controls);
        return card;
    }
    async function route() {
        const version = ++requestVersion;
        const params = audioRoute();
        const day = params.get('audio');
        const valid = /^\d{4}-\d{2}-\d{2}$/.test(day || '');
        page.hidden = !valid;
        if (!valid) {
            for (const audio of sentences.querySelectorAll('audio')) audio.pause();
            for (const menu of sentences.querySelectorAll('.audio-options[open]')) menu.open = false;
            return;
        }
        document.querySelector('#library-home').hidden = true;
        document.querySelector('#lesson-frame').hidden = true;
        document.title = dayLabel(day) + ' — Your audio · IELTS Speak King';
        document.querySelector('#audio-day-title').textContent = dayLabel(day);
        error.hidden = true;
        if (currentDay !== day) {
            for (const audio of sentences.querySelectorAll('audio')) audio.pause();
            sentences.replaceChildren();
            currentDay = day;
        }
        try {
            const items = await get('/api/audio/' + day);
            if (version !== requestVersion) return;
            const saved = new Set(items.map(item => 'clip-' + item.id));
            for (const card of sentences.querySelectorAll('.audio-sentence')) {
                if (!saved.has(card.id)) card.remove();
            }
            if (items.length) sentences.querySelector('.library-empty')?.remove();
            for (const item of [...items].reverse()) {
                if (!document.getElementById('clip-' + item.id)) sentences.prepend(sentenceCard(item));
            }
            if (!items.length) sentences.replaceChildren(element('p', 'library-empty', 'No audio has been saved for this date yet.'));
            for (const card of sentences.querySelectorAll('.audio-sentence')) card.toggleAttribute('data-selected', card.id === 'clip-' + params.get('clip'));
            if (params.get('clip')) document.getElementById('clip-' + params.get('clip'))?.scrollIntoView({block:'center'});
        } catch (failure) {
            if (version !== requestVersion) return;
            error.textContent = failure.message;
            error.hidden = false;
        }
    }
    document.addEventListener('click', event => {
        for (const menu of sentences.querySelectorAll('.audio-options[open]')) {
            if (!menu.contains(event.target)) menu.open = false;
        }
    });
    window.addEventListener('hashchange', route);
    window.addEventListener('listening:catalog', route);
    window.addEventListener('listening:audio', refresh);
    route();
    refresh();
})();
