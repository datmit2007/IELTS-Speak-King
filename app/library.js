{
    const script = document.currentScript;
    const list = document.querySelector('#library-list');
    const base = new URL(script.dataset.root, document.baseURI);
    const current = script.dataset.current;
    const catalog = window.listeningCatalog || [];
    const compactCount = new Intl.NumberFormat('en', {notation:'compact', maximumFractionDigits:1});
    const namespace = 'english-listening:watch-progress:v1';
    const home = new URL('index.html', base);
    const lessonPage = folder => new URL('app/Projects/asr/' + encodeURIComponent(folder) + '/index.html', base);
    const watchLink = folder => {
        const url = new URL(home);
        url.hash = 'watch=' + encodeURIComponent(folder);
        return url;
    };
    if (current && window.parent === window && !new URL(location.href).searchParams.has('standalone')) {
        location.replace(watchLink(current).href);
    } else {
        setup();
    }

    function displayTime(seconds) {
        const parts = [Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60];
        if (seconds >= 3600) parts.unshift(Math.floor(seconds / 3600));
        return parts.map((v, i) => i ? String(v).padStart(2, '0') : String(v)).join(':');
    }

    function uploadDate(value) {
        if (!/^\d{8}$/.test(value || '')) return '';
        const date = new Date(value.slice(0, 4) + '-' + value.slice(4, 6) + '-' + value.slice(6));
        return Number.isNaN(date.getTime()) ? '' : new Intl.DateTimeFormat('en', {
            year:'numeric', month:'short', day:'numeric', timeZone:'UTC',
        }).format(date);
    }

    function countLabel(value, noun) {
        return Number.isInteger(value) && value >= 0
            ? compactCount.format(value) + ' ' + noun + (value === 1 ? '' : 's')
            : '';
    }

    function viewCount(data) {
        return countLabel(data.view_count, 'view');
    }

    function videoStats(data) {
        return [viewCount(data), uploadDate(data.upload_date || data.release_date)].filter(Boolean).join(' · ');
    }

    function setOptionalText(element, value) {
        if (!element) return;
        element.textContent = value || '';
        element.hidden = !value;
    }

    function channelAvatar(item) {
        if (!item?.avatar?.startsWith('data:image/jpeg;base64,')) return null;
        const image = document.createElement('img');
        image.className = 'channel-avatar';
        image.src = item.avatar;
        image.alt = '';
        image.loading = 'lazy';
        image.addEventListener('error', () => image.remove(), {once:true});
        return image;
    }

    function youtubeChannelLink(metadata) {
        const url = metadata.channel_url;
        if (typeof url === 'string' && /^https:\/\/(?:www\.)?youtube\.com\/(?:channel\/UC[\w-]{22}|@[^/?#]+)\/?$/i.test(url)) {
            return url;
        }
        return /^UC[\w-]{22}$/.test(metadata.channel_id || '')
            ? 'https://www.youtube.com/channel/' + metadata.channel_id : '';
    }

    function exportLink(folder, title) {
        const url = new URL('api/projects/export', base);
        url.searchParams.set('folder', folder);
        const link = document.createElement('a');
        link.className = 'library-export';
        link.href = url.href;
        link.download = '';
        link.textContent = 'Export ZIP';
        link.setAttribute('aria-label', 'Export ZIP for ' + title);
        return link;
    }

    function renderWatchInfo(item) {
        const metadata = item?.metadata || {};
        const name = metadata.channel || metadata.uploader;
        const source = document.querySelector('#watch-source');
        if (!source) return;
        const link = document.querySelector('#watch-channel-link');
        const subscribe = document.querySelector('#watch-subscribe');
        const url = youtubeChannelLink(metadata);
        source.hidden = !name;
        setOptionalText(document.querySelector('#watch-channel'), name);
        setOptionalText(document.querySelector('#watch-subscribers'), countLabel(metadata.channel_follower_count, 'subscriber'));
        document.querySelector('#watch-verified').toggleAttribute('hidden', metadata.channel_is_verified !== true);
        const avatar = channelAvatar(item);
        if (avatar) link.prepend(avatar);
        if (url) {
            link.href = url;
            subscribe.href = url;
        }
        subscribe.hidden = !url;
        setOptionalText(document.querySelector('#watch-views'), viewCount(metadata));
        setOptionalText(document.querySelector('#watch-date'), uploadDate(metadata.upload_date || metadata.release_date));
        if (location.protocol !== 'file:') {
            document.querySelector('.watch-meta-row')?.append(exportLink(current, item?.title || current));
        }
    }

    function setup() {
        const cards = new Map();
        const openDelete = setupDeletion();
        function renderCards() {
            cards.clear();
            list.replaceChildren();
            const entries = catalog.filter(item => item.folder !== current);
            for (const item of entries) {
                const url = lessonPage(item.folder);
                const link = document.createElement('a');
                link.className = 'library-card';
                link.href = watchLink(item.folder).href;
                if (current) link.target = '_top';
                const poster = document.createElement('span');
                poster.className = 'library-poster';
                if (item.poster) {
                    const image = document.createElement('img');
                    image.src = new URL('poster.jpg', url).href;
                    image.alt = '';
                    image.loading = 'lazy';
                    poster.append(image);
                }
                const time = document.createElement('time');
                time.textContent = displayTime(Math.round(item.duration / 1000));
                const bar = document.createElement('progress');
                bar.className = 'watch-progress';
                bar.max = item.duration / 1000;
                bar.hidden = true;
                bar.setAttribute('aria-label', 'Watch progress');
                poster.append(time, bar);
                const title = document.createElement('strong');
                title.textContent = item.title;
                const details = document.createElement('span');
                details.className = 'library-card-details';
                details.append(title);
                const avatar = current ? null : channelAvatar(item);
                if (avatar) details.prepend(avatar);
                const metadata = item.metadata || {};
                const channel = metadata.channel || metadata.uploader;
                const stats = videoStats(metadata);
                const lines = current ? [channel, stats] : [[channel, stats].filter(Boolean).join(' · ')];
                for (const content of lines.filter(Boolean)) {
                    const line = document.createElement('span');
                    line.className = 'library-meta';
                    line.textContent = content;
                    details.append(line);
                }
                link.append(poster, details);
                const card = document.createElement('article');
                card.className = 'library-item';
                if (/^#[0-9a-f]{6}$/i.test(item.poster_color || '')) {
                    card.style.setProperty('--poster-color', item.poster_color);
                }
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'library-delete';
                remove.setAttribute('aria-label', 'Delete ' + item.title);
                remove.title = 'Delete project';
                remove.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6m4-6v6"/></svg>';
                remove.addEventListener('click', () => openDelete(item));
                card.append(link);
                if (!current && location.protocol !== 'file:') {
                    card.classList.add('library-item--actions');
                    const actions = document.createElement('div');
                    actions.className = 'library-item-actions';
                    actions.append(exportLink(item.folder, item.title), remove);
                    card.append(actions);
                } else card.append(remove);
                list.append(card);
                cards.set(item.folder, {link, title, bar});
            }

            if (!entries.length && !current) {
                const message = document.createElement('p');
                message.className = 'library-empty';
                message.textContent = 'Use Create to add your first video.';
                list.append(message);
            }
            if (current) list.closest('.library-section').hidden = !entries.length;
        }

        function setupDeletion() {
            const dialog = document.createElement('dialog');
            dialog.className = 'delete-dialog';
            dialog.setAttribute('aria-labelledby', 'delete-title');
            dialog.innerHTML = `<h2 id="delete-title">Permanently delete this video?</h2>
                <div class="delete-video">
                    <div class="delete-poster"><img alt=""><time></time></div>
                    <div class="delete-video-info">
                        <p class="delete-video-title"></p>
                        <p class="delete-video-meta" data-channel hidden></p>
                        <p class="delete-video-meta" data-date hidden></p>
                        <p class="delete-video-meta" data-views hidden></p>
                    </div>
                </div>
                <label class="delete-confirm"><input type="checkbox"><span>I understand this permanently deletes the video, transcript and all files in this project folder.</span></label>
                <p class="delete-error" role="alert" hidden></p>
                <div class="delete-actions"><button type="button" class="delete-cancel">Cancel</button><button type="button" class="delete-forever" disabled>Delete forever</button></div>`;
            document.body.append(dialog);
            const checkbox = dialog.querySelector('input');
            const confirm = dialog.querySelector('.delete-forever');
            const cancel = dialog.querySelector('.delete-cancel');
            const error = dialog.querySelector('.delete-error');
            let selected = null;
            let deleting = false;
            checkbox.addEventListener('change', () => { confirm.disabled = !checkbox.checked || deleting; });
            cancel.addEventListener('click', () => dialog.close());
            dialog.addEventListener('cancel', event => { if (deleting) event.preventDefault(); });
            confirm.addEventListener('click', async () => {
                if (!selected || !checkbox.checked || deleting) return;
                deleting = true;
                checkbox.disabled = cancel.disabled = confirm.disabled = true;
                confirm.textContent = 'Deleting…';
                error.hidden = true;
                try {
                    const response = await fetch(new URL('api/projects/delete', base), {
                        method:'POST', headers:{'Content-Type':'application/json'},
                        body:JSON.stringify({folder:selected.folder, confirmed:true}),
                    });
                    const result = await response.json();
                    if (!response.ok) throw new Error(result.error || 'Could not delete this project.');
                    if (current) {
                        catalog.splice(0, catalog.length, ...result.catalog);
                        renderCards();
                        window.parent.postMessage({type:'listening:catalog-changed', deleted:result.deleted}, location.origin);
                    } else {
                        window.dispatchEvent(new CustomEvent('listening:project-deleted', {detail:result.deleted}));
                        window.dispatchEvent(new CustomEvent('listening:catalog', {detail:result.catalog}));
                    }
                    dialog.close();
                } catch (failure) {
                    error.textContent = failure.message;
                    error.hidden = false;
                } finally {
                    deleting = false;
                    checkbox.disabled = cancel.disabled = false;
                    confirm.disabled = !checkbox.checked;
                    confirm.textContent = 'Delete forever';
                }
            });
            return item => {
                selected = item;
                checkbox.checked = false;
                confirm.disabled = true;
                error.hidden = true;
                const image = dialog.querySelector('img');
                image.parentElement.hidden = !item.poster;
                if (item.poster) image.src = new URL('poster.jpg', lessonPage(item.folder)).href;
                else image.removeAttribute('src');
                const duration = displayTime(Math.round(item.duration / 1000));
                dialog.querySelector('time').textContent = duration;
                dialog.querySelector('.delete-video-title').textContent = item.title;
                const metadata = item.metadata || {};
                const date = uploadDate(metadata.upload_date || metadata.release_date);
                setOptionalText(dialog.querySelector('[data-channel]'), metadata.channel || metadata.uploader);
                setOptionalText(dialog.querySelector('[data-date]'), date && 'Uploaded ' + date);
                setOptionalText(dialog.querySelector('[data-views]'), [viewCount(metadata), item.poster ? '' : duration].filter(Boolean).join(' · '));
                dialog.showModal();
                cancel.focus();
            };
        }
        renderCards();

        const updateCards = state => {
            for (const [folder, card] of cards) {
                const progress = state[folder];
                const time = progress?.time || 0;
                card.bar.hidden = !progress?.finished && time <= 0;
                card.bar.value = progress?.finished ? card.bar.max : time;
                const label = progress?.finished ? 'Watched' : 'Resume at ' + displayTime(time);
                card.link.title = card.bar.hidden ? card.title.textContent : label;
                card.link.setAttribute('aria-label', card.bar.hidden ? card.title.textContent : card.title.textContent + ' — ' + label);
            }
        };
        if (current) {
            renderWatchInfo(catalog.find(item => item.folder === current));
            if (window.parent !== window) trackLesson(updateCards);
        } else {
            manageLibrary(updateCards, renderCards);
        }
    }

    function manageLibrary(updateCards, renderCards) {
        const landing = document.querySelector('#library-home');
        const frame = document.querySelector('#lesson-frame');
        const state = Object.create(null);
        try { Object.assign(state, JSON.parse(localStorage.getItem(namespace) || '{}')); } catch {}
        for (const {folder, previous_folder} of catalog) {
            if (previous_folder && !state[folder] && state[previous_folder]) {
                state[folder] = state[previous_folder];
            }
        }
        const progressURL = new URL('api/watch-progress', base);
        let lastUpdated = 0;
        function saveProgress(folder, progress) {
            return fetch(progressURL, {method:'POST', keepalive:true,
                headers:{'Content-Type':'application/json'}, body:JSON.stringify({folder, ...progress}),
            }).catch(() => {});
        }
        const progressReady = fetch(progressURL, {cache:'no-store'}).then(async response => {
            if (!response.ok) return;
            const stored = await response.json();
            for (const {folder, previous_folder} of catalog) {
                const saved = stored[folder] || (previous_folder && stored[previous_folder]);
                if (saved) {
                    state[folder] = saved;
                    lastUpdated = Math.max(lastUpdated, saved.updated || 0);
                }
                if (!stored[folder] && Number.isFinite(state[folder]?.time)) {
                    void saveProgress(folder, {...state[folder], updated:0});
                }
            }
            updateCards(state);
        }).catch(() => {});
        let selected = '';
        window.addEventListener('keydown', event => {
            if (!selected || event.defaultPrevented || event.repeat ||
                event.ctrlKey || event.altKey || event.metaKey || event.shiftKey ||
                event.target?.closest?.('input, textarea, select, [contenteditable], dialog')) return;
            const message = event.code === 'KeyT' ? {type:'listening:toggle-transcript'}
                : /^[0-9]$/.test(event.key) ? {type:'listening:seek-percent-key', digit:Number(event.key)}
                : null;
            if (!message) return;
            event.preventDefault();
            frame.contentWindow?.postMessage(message, location.origin === 'null' ? '*' : location.origin);
        });
        window.addEventListener('listening:project-deleted', event => {
            delete state[event.detail];
            try { localStorage.setItem(namespace, JSON.stringify(state)); } catch {}
        });
        function setVideoFullscreen(enabled) {
            if (document.body.classList.contains('video-fullscreen') === enabled) return;
            document.body.classList.toggle('video-fullscreen', enabled);
            if (window.speakKingDesktop) {
                window.chrome?.webview?.postMessage('speak-king:fullscreen:' + (enabled ? 'enter' : 'exit'));
                window.webkit?.messageHandlers?.speakKingWindow?.postMessage(enabled);
            }
        }
        function setCaptionAmbient(colors = []) {
            if (window.speakKingDesktop)
                window.chrome?.webview?.postMessage('speak-king:ambient:' + colors.join(','));
        }
        window.addEventListener('pagehide', () => setVideoFullscreen(false));
        window.addEventListener('message', event => {
            if (selected && event.source === frame.contentWindow && event.origin === location.origin &&
                    event.data?.type === 'listening:ambient-caption' && event.data.path === lessonPage(selected).pathname) {
                const colors = event.data.colors;
                if (Array.isArray(colors) && (colors.length === 0 || colors.length === 5) &&
                        colors.every(color => typeof color === 'string' && /^[0-9a-f]{6}$/.test(color))) setCaptionAmbient(colors);
                return;
            }
            if (selected && event.source === frame.contentWindow && event.origin === location.origin &&
                    event.data?.type === 'listening:video-fullscreen' && typeof event.data.enabled === 'boolean') {
                setVideoFullscreen(event.data.enabled);
                return;
            }
            if (event.source === frame.contentWindow && event.data?.type === 'listening:catalog-changed') {
                fetch(new URL('api/catalog', base), {cache:'no-store'}).then(response => response.json()).then(entries => {
                    window.dispatchEvent(new CustomEvent('listening:project-deleted', {detail:event.data.deleted}));
                    window.dispatchEvent(new CustomEvent('listening:catalog', {detail:entries}));
                }).catch(() => {});
                return;
            }
            if (event.origin !== location.origin || event.source !== frame.contentWindow || !selected || event.data?.folder !== selected) return;
            const message = event.data;
            if (message.type === 'listening:ready') {
                progressReady.then(() => {
                    if (selected === message.folder) frame.contentWindow.postMessage({type:'listening:resume', folder:selected, state}, location.origin);
                });
            } else if (message.type === 'listening:progress' && Number.isFinite(message.time) && Number.isFinite(message.duration) && message.duration > 0) {
                lastUpdated = Math.max(Date.now(), lastUpdated + 1);
                state[selected] = {
                    time: Math.max(0, Math.min(message.time, message.duration)),
                    finished: message.finished === true,
                    updated: lastUpdated,
                };
                void saveProgress(selected, state[selected]);
                try { localStorage.setItem(namespace, JSON.stringify(state)); } catch {}
            }
        });
        function route() {
            updateCards(state);
            let id = '';
            try {
                if (location.hash.startsWith('#watch=')) id = decodeURIComponent(location.hash.slice(7));
            } catch {}
            const lesson = catalog.find(item => item.folder === id || item.previous_folder === id);
            if (lesson && id !== lesson.folder) {
                id = lesson.folder;
                history.replaceState(null, '', watchLink(id).href);
            }
            landing.hidden = Boolean(lesson);
            frame.hidden = !lesson;
            document.title = lesson ? lesson.title + ' — IELTS Speak King' : 'IELTS Speak King';
            if (lesson && selected !== id) {
                setVideoFullscreen(false);
                setCaptionAmbient();
                selected = id;
                frame.src = lessonPage(id).href;
                window.scrollTo(0, 0);
            } else if (!lesson) {
                setVideoFullscreen(false);
                if (selected) setCaptionAmbient();
                selected = '';
                frame.removeAttribute('src');
                updateCards(state);
            }
        }
        window.addEventListener('hashchange', route);
        window.addEventListener('listening:catalog', event => {
            catalog.splice(0, catalog.length, ...event.detail);
            renderCards();
            route();
        });
        window.addEventListener('pageshow', () => updateCards(state));
        route();
    }

    function trackLesson(updateCards) {
        const video = document.querySelector('video');
        let resume;
        let ready = false;
        let last;
        let sentAt = -Infinity;
        function restore() {
            if (ready || !resume || !Number.isFinite(video.duration) || video.duration <= 0) return;
            const progress = resume[current];
            if (progress && !progress.finished && Number.isFinite(progress.time) &&
                progress.time > 0 && progress.time < video.duration) {
                video.currentTime = progress.time;
                last = progress.time;
            }
            ready = true;
            video.play().catch(() => {});
        }
        function publish(force, finished = false) {
            if (!ready || !Number.isFinite(video.duration) || video.duration <= 0) return;
            const time = video.currentTime;
            if (!force && performance.now() - sentAt < 700) return;
            if (time === last && !finished) return;
            sentAt = performance.now();
            last = time;
            window.parent.postMessage({type:'listening:progress', folder:current, time, duration:video.duration, finished}, '*');
        }
        window.addEventListener('message', event => {
            if (event.source !== window.parent || event.data?.type !== 'listening:resume' || event.data.folder !== current) return;
            resume = event.data.state || {};
            updateCards(resume);
            restore();
        });
        video.addEventListener('loadedmetadata', restore);
        video.addEventListener('timeupdate', () => publish(false));
        for (const event of ['pause', 'seeked']) video.addEventListener(event, () => publish(true, video.ended));
        video.addEventListener('ended', () => publish(true, true));
        window.addEventListener('pagehide', () => publish(true, video.ended));
        window.parent.postMessage({type:'listening:ready', folder:current}, '*');
    }
}
