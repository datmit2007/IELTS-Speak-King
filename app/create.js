(() => {
    if (location.protocol === 'file:') return; // index.html redirects to the local app.
    const dialog = document.querySelector('#create-dialog');
    const form = document.querySelector('#create-form');
    const fileInput = document.querySelector('#create-file');
    const urlInput = document.querySelector('#create-url');
    const drop = document.querySelector('#create-drop');
    const submit = document.querySelector('#create-submit');
    const webview = window.chrome?.webview;
    const macVideo = window.webkit?.messageHandlers?.speakKingVideo;
    const windowsMove = window.speakKingDesktop && typeof webview?.postMessageWithAdditionalObjects === 'function';
    const error = document.querySelector('#create-error');
    const progress = document.querySelector('#create-progress');
    const badge = document.querySelector('#create-job');
    const meter = document.querySelector('#create-meter');
    const videoActivity = document.querySelector('#video-activity');
    const videoTasks = [...videoActivity.querySelectorAll('[data-task]')];
    const watch = document.querySelector('#create-watch');
    const retry = document.querySelector('#create-retry');
    const referenceButton = document.querySelector('#create-reference');
    const ttsForm = document.querySelector('#tts-form');
    const ttsModel = ttsForm.elements['tts-model'];
    const ttsVoice = document.querySelector('#tts-voice');
    const referenceVoice = document.querySelector('#tts-reference');
    const referenceEditor = document.querySelector('#reference-editor');
    const referenceForm = document.querySelector('#reference-voice-form');
    const referenceName = document.querySelector('#reference-name');
    const referenceFile = document.querySelector('#reference-file');
    const referenceTranscript = document.querySelector('#reference-transcript');
    const referenceStatus = document.querySelector('#reference-status');
    const referenceSave = document.querySelector('#reference-save');
    const ttsText = document.querySelector('#tts-text');
    const ttsSubmit = document.querySelector('#tts-submit');
    const voiceControls = document.querySelector('#voice-design-controls');
    const voicePreset = document.querySelector('#voice-preset');
    const voiceInstruction = document.querySelector('#voice-instruction');
    const resultPanel = document.querySelector('#tts-result');
    const listen = document.querySelector('#tts-listen');
    const loadModel = document.querySelector('#tts-load');
    const sessionStrip = document.querySelector('#tts-session-strip');
    const unloadButtons = [...document.querySelectorAll('[data-unload-model]')];
    const createActions = document.querySelector('.create-actions');
    const homeHeading = document.querySelector('.library-heading');
    const audioActions = document.querySelector('#audio-create-actions');
    const watchActions = document.querySelector('#watch-create-actions');
    const lessonFrame = document.querySelector('#lesson-frame');
    let watchLayoutObserver;
    function alignWatchActions() {
        const page = lessonFrame.contentDocument;
        const sidebar = page?.querySelector('#lesson-sidebar');
        const edge = sidebar?.getClientRects().length ? sidebar : page?.querySelector('#media-slot');
        if (!edge || lessonFrame.hidden) return;
        const right = document.documentElement.clientWidth - lessonFrame.getBoundingClientRect().left - edge.getBoundingClientRect().right;
        watchActions.style.right = Math.max(0, right) + 'px';
    }
    lessonFrame.addEventListener('load', () => {
        const page = lessonFrame.contentDocument;
        function syncWatchScroll() {
            const scrollTop = page?.scrollingElement?.scrollTop ?? 0;
            watchActions.style.translate = '0 ' + (-scrollTop) + 'px';
        }
        page?.addEventListener('scroll', syncWatchScroll, {passive: true});
        syncWatchScroll();

        watchLayoutObserver?.disconnect();
        watchLayoutObserver = new ResizeObserver(alignWatchActions);
        const viewer = page?.querySelector('#viewer');
        if (viewer) watchLayoutObserver.observe(viewer);
        alignWatchActions();
    });
    window.addEventListener('resize', alignWatchActions);
    const draftKey = 'english-listening:create-draft:v1';
    let voicePresets = null;
    const tabs = document.querySelector('.create-tabs');
    const asrTab = document.querySelector('#create-tab-asr');
    const ttsTab = document.querySelector('#create-tab-tts');
    let creationType = 'asr';
    let models = [];
    let resources;
    let loadedAudio = '';
    let file = null;
    let job = null;
    let session = null;
    let lastAudio = null;
    let restored = false;
    let draft = null;
    let connected = false;
    let sending = false;
    let uploadingReference = false;
    let pendingModelAction = null;
    let uploadPercent = null;
    let mode = 'create';
    let pollTimer;
    let autoOpenId = '';
    let loadedLesson = '';
    const busy = () => sending || ['uploading', 'running'].includes(job?.status) || ['loading', 'generating', 'unloading'].includes(session?.status);
    const modelReady = () => session?.status === 'ready';
    const isTTSJob = () => job?.kind?.startsWith('tts');
    const showError = message => { error.textContent = message; error.hidden = !message; };
    const watchURL = folder => '#watch=' + encodeURIComponent(folder);
    const modelKey = () => ttsModel.value === 'qwen3' && ttsVoice.value === 'design' ? 'qwen3_design' : ttsModel.value;
    const modelAvailable = () => models.find(model => model.id === modelKey())?.available;
    const pack = key => resources?.packs.find(item => item.id === key);
    const asrMode = () => file?.native ? 'both' : form.elements['asr-mode'].value;
    const asrAvailability = () => resources?.asr_modes?.[asrMode()];
    const referenceReady = () => pack('reference')?.available;
    const referenceMissing = () => job?.models?.reference?.detail === 'pack-missing';
    const referenceNeedsAttention = () => job?.status === 'complete' && job.lesson &&
        (referenceMissing() || job.models?.reference?.status === 'error');
    const videoSourceReady = () => asrAvailability()?.[file ? 'video' : 'url'] === true;
    const sentenceLines = () => ttsText.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
    const audioToken = () => job?.id + ':' + (job?.audio_ids?.length || 0);
    const audioURL = (audio = job) => '#audio=' + audio.audio_day + '&clip=' + audio.audio_ids[audio.audio_ids.length - 1];

    function saveDraft() {
        draft = {creationType, model:ttsModel.value, voice:ttsVoice.value, preset:voicePreset.value,
            instruction:voiceInstruction.value, text:ttsText.value,
            reference:referenceVoice.value || draft?.reference || ''};
        try { localStorage.setItem(draftKey, JSON.stringify(draft)); } catch {}
    }
    function setReferenceVoices(voices, preferred = referenceVoice.value || draft?.reference) {
        referenceVoice.replaceChildren(...voices.map(voice => new Option(voice.name, voice.id)));
        if (voices.some(voice => voice.id === preferred)) referenceVoice.value = preferred;
        referenceVoice.optionPicker?.refresh();
    }

    function setModel(key) {
        ttsModel.value = key === 'chatterbox' ? 'chatterbox' : 'qwen3';
        ttsVoice.value = key === 'qwen3_design' ? 'design' : 'clone';
    }
    function placeActions() {
        const route = new URLSearchParams(location.hash.slice(1));
        const watching = route.has('watch');
        watchActions.hidden = !watching;
        const target = watching ? watchActions : route.has('audio') ? audioActions : homeHeading;
        if (createActions.parentElement !== target) target.append(createActions);
        if (watching) requestAnimationFrame(alignWatchActions);
    }

    function renderVideoActivity(status) {
        const stage = job?.stage;
        const hasVideo = Boolean(job?.lesson);
        const choice = job?.asr_mode || (job ? 'both' : asrMode());
        const lanes = job?.kind === 'asr_reference' ? ['video', 'reference']
            : choice === 'both' ? ['video', 'nano', 'reference'] : ['video', choice];
        videoActivity.dataset.count = lanes.length;
        const videoLabels = {upload:'Receiving video', starting:'Getting video', download:'Downloading video',
            preparing:'Preparing video', audio:'Extracting audio', nano:'Audio ready', full:'Audio ready', rendering:'Building player'};
        const modelLabels = {loading:'Loading model', ready:'Ready · waiting for audio', transcribing:'Transcribing',
            complete:'Transcript ready', skipped:'No new transcript needed', error:'Could not finish', stopped:'Stopped'};
        for (const row of videoTasks) {
            const key = row.dataset.task;
            row.hidden = !lanes.includes(key);
            if (row.hidden) continue;
            const model = job?.models?.[key];
            const isVideo = key === 'video';
            let state = isVideo ? hasVideo ? 'complete' : status === 'error' ? 'error' : 'working'
                : model?.status || (status === 'complete' || (hasVideo && key !== 'reference') ? 'complete' : 'queued');
            if (status === 'error' && !['complete', 'skipped', 'error'].includes(state)) state = 'stopped';
            let label = isVideo ? hasVideo ? 'Ready to watch' : status === 'error' ? 'Stopped'
                : videoLabels[stage] || (uploadPercent !== null ? 'Receiving video' : 'Getting video')
                : modelLabels[state] || (status === 'error' ? 'Stopped' : 'Waiting to start');
            if (key === 'reference' && model?.detail === 'pack-missing') label = 'Skipped · pack not installed';
            if (model?.detail === 'reused') label = 'Using the saved transcript';
            const percent = (isVideo ? uploadPercent : null) ?? job?.percentages?.[key];
            const showPercent = status !== 'error' && percent != null &&
                (state === 'transcribing' || (isVideo && ['upload', 'download', 'preparing', 'audio'].includes(stage || 'upload')));
            row.dataset.state = state;
            row.querySelector('.video-task-state').textContent = label + (showPercent ? ' · ' + Math.floor(percent) + '%' : '');
            const bar = row.querySelector('progress');
            bar.hidden = !showPercent;
            if (showPercent) bar.value = percent;
        }
    }

    function showResource(id, title, message, key, action) {
        document.querySelector('#' + id + '-resource').hidden = !title;
        if (!title) return;
        document.querySelector('#' + id + '-resource-title').textContent = title;
        document.querySelector('#' + id + '-resource-message').textContent = message;
        const button = document.querySelector('#' + id + '-resource-get');
        button.dataset.resourcePack = key;
        button.textContent = action;
        button.hidden = !action;
    }

    function renderResources(preparingModel) {
        if (!resources) return;
        const selection = asrMode();
        if (!videoSourceReady()) {
            const fullMissing = selection === 'full' || (selection === 'both' &&
                resources.asr_modes.nano[file ? 'video' : 'url']);
            const key = fullMissing ? 'reference' : 'default';
            showResource('video', pack(key)?.name || 'Resources required',
                'Required for this selection. Missing: ' + (asrAvailability()?.missing.join(', ') || 'video tools') + '.',
                key, fullMissing ? 'Get Cohere 2.0' : 'Get Nano');
        } else {
            showResource('video', '', '', '', '');
        }
        const selected = pack(modelKey());
        const transfer = resources.download;
        const downloading = selected && transfer?.id === selected.id && ['downloading', 'installing'].includes(transfer.status);
        showResource('tts', !preparingModel && !modelAvailable() && selected ? selected.name : '',
            downloading ? 'Installation in progress. You can keep writing your sentences.'
                : selected?.available ? 'Restore the bundled Python runtime to use this model.'
                : selected?.partial ? 'Download the remaining files to use this model.' : 'Download this model to create audio with it.',
            modelKey(), downloading ? 'View download' : selected?.available ? '' : 'Get model');
    }

    function render() {
        const active = busy();
        document.querySelector('#asr-options').hidden = !!file?.native;
        if (active) mode = 'job';
        const preparingModel = pendingModelAction === 'load' || (!pendingModelAction && job?.kind === 'tts_model' && job.status === 'running');
        const isTTS = mode === 'job' ? isTTSJob() || (!job && creationType === 'tts') : creationType === 'tts';
        form.hidden = mode !== 'create' || creationType !== 'asr';
        ttsForm.hidden = !preparingModel && (mode !== 'create' || creationType !== 'tts');
        tabs.hidden = mode !== 'create';
        progress.hidden = mode !== 'job' || preparingModel;
        document.querySelector('#tts-loading').hidden = !preparingModel;
        document.querySelector('#tts-loading-title').textContent = (models.find(model => model.id === (pendingModelAction === 'load' ? modelKey() : job?.model))?.name || 'Voice model') + ' loading…';
        document.querySelector('#tts-model-options').hidden = preparingModel;
        document.querySelector('#tts-voice-settings').hidden = preparingModel;
        resultPanel.hidden = mode !== 'result' || !lastAudio;
        for (const tab of [asrTab, ttsTab]) {
            const selected = tab === (creationType === 'tts' ? ttsTab : asrTab);
            tab.setAttribute('aria-selected', String(selected));
            tab.tabIndex = selected ? 0 : -1;
        }
        document.querySelector('#create-title').textContent = mode === 'create' ? 'Create' :
            isTTS || mode === 'result' ? 'Create audio' : 'Add a video';
        submit.disabled = !connected || active || !videoSourceReady() || (!file && !urlInput.value.trim());
        const lines = sentenceLines();
        const designing = modelKey() === 'qwen3_design';
        const validVoice = designing ? voiceInstruction.value.trim() : referenceVoice.value;
        ttsSubmit.disabled = !connected || active || uploadingReference || !lines.length || lines.length > 20 ||
            !modelAvailable() || !validVoice;
        document.querySelector('#tts-reference-field').hidden = designing;
        referenceEditor.hidden = designing || preparingModel;
        referenceVoice.optionPicker?.refresh();
        referenceSave.disabled = !connected || active || uploadingReference;
        referenceSave.textContent = uploadingReference ? 'Saving…' : 'Save voice';
        document.querySelector('#tts-count').textContent = lines.length + (lines.length === 1 ? ' sentence' : ' sentences');
        document.querySelector('#tts-voice-field').hidden = ttsModel.value !== 'qwen3';
        ttsVoice.optionPicker?.refresh();
        voiceControls.hidden = !designing || preparingModel;
        voicePreset.optionPicker?.refresh();
        const sameModel = modelReady() && session.model === modelKey();
        sessionStrip.hidden = !modelReady() || preparingModel;
        document.querySelector('#tts-session-name').textContent = session?.model_name + ' is loaded';
        loadModel.hidden = sameModel || preparingModel || !modelAvailable();
        loadModel.disabled = !connected || active;
        loadModel.textContent = modelReady() ? 'Switch model' : 'Load model';
        ttsSubmit.textContent = preparingModel ? 'Loading model…' : modelReady() && !sameModel ? 'Switch & generate' : 'Generate audio';
        for (const button of unloadButtons) button.disabled = !connected || active || !modelReady();
        const sessionVisible = session?.model && !['unloaded', 'error'].includes(session.status);
        badge.hidden = !active && !sessionVisible && !referenceNeedsAttention() && job?.status !== 'error' && session?.status !== 'error';
        badge.textContent = sessionVisible ? session.model_name + (session.status === 'ready' ? ' loaded' : session.status === 'loading' ? ' loading…' : session.status === 'unloading' ? ' unloading…' : ' working…') : active ? 'Processing…' : referenceNeedsAttention() ? 'Cohere reference' : 'Needs attention';
        badge.title = sessionVisible ? 'Open model controls' : 'Open processing status';
        badge.dataset.active = String(active);
        badge.dataset.loaded = String(Boolean(sessionVisible));
        renderResources(preparingModel);
        if (lastAudio) {
            listen.href = audioURL(lastAudio);
            const count = lastAudio.audio_ids.length;
            document.querySelector('#tts-result-summary').textContent = (lastAudio.model_name || lastAudio.name?.split(' · ')[0] || 'Audio') + ' · ' + count + (count === 1 ? ' sentence saved' : ' sentences saved');
            document.querySelector('#tts-result-text').textContent = lastAudio.texts?.join('\n') || '';
            document.querySelector('#tts-result-session').textContent = modelReady() ? session.model_name + ' stays loaded. Close this window or listen, then come back to create more.' : 'Your audio is saved in the library. Load a model when you want to create more.';
        }
        if (!job && !sending) return;
        const status = job?.status || 'uploading';
        const modelAction = ['tts_model', 'tts_unload'].includes(job?.kind);
        const stages = {upload:-1, starting:-1, download:0, preparing:1, audio:1, nano:2, full:2, rendering:2, reference:3, complete:4};
        const stage = isTTS ? ({tts_loading:0, tts_generating:1, complete:4}[job?.stage] ?? -1) : stages[job?.stage] ?? -1;
        const titles = isTTS ? ['Loading your voice model', 'Generating your audio'] : ['Getting your video', 'Preparing your video', 'Creating the English transcript', 'Preparing the reference transcript'];
        progress.querySelector('.create-progress-kicker').textContent = isTTS ? 'TEXT TO SPEECH' : 'VIDEO IMPORT';
        document.querySelector('#create-progress-title').textContent = status === 'error' ? 'Processing stopped' : job?.kind === 'tts_unload' ? (status === 'complete' ? 'Model unloaded' : 'Releasing your model') : job?.kind === 'tts_model' ? (status === 'complete' ? 'Your model is ready' : 'Loading your voice model') : status === 'complete' || (!isTTS && job?.lesson) ? (isTTS ? 'Your audio is ready' : 'Your video is ready') : titles[Math.max(0, stage)] || 'Preparing your video';
        document.querySelector('#create-source').textContent = job?.name || file?.name || urlInput.value;
        const message = status === 'error' ? job.message : isTTS ? status === 'complete' ? 'Audio saved with your original text and model name.' : job?.audio_ids?.length ? job.audio_ids.length + ' audio saved. The remaining sentences are still being generated.' : 'Generating speech on this computer.' : status === 'complete' ? job.message
            : job?.lesson ? (job?.asr_mode && job.asr_mode !== 'both' ? 'Your transcript is ready.'
                : referenceMissing() ? 'Your video is ready. The reference pass is optional.' : 'You can watch the video while the reference pass runs.')
            : stage === 2 ? 'The video opens as soon as the English transcript is ready.' : 'The first model loads while the video is being prepared.';
        document.querySelector('#create-status').textContent = modelAction ? session?.message || job.message : message;
        const details = Object.values(job?.models || {}).filter(model => model.detail && model.detail !== 'pack-missing').map(model => model.detail);
        document.querySelector('#create-log').textContent = [job?.message || message, ...details].join('\n');
        videoActivity.hidden = isTTS;
        if (!isTTS) renderVideoActivity(status);
        if (uploadPercent !== null || status === 'complete') meter.value = uploadPercent ?? 100;
        else meter.removeAttribute('value');
        meter.hidden = !isTTS || status === 'error';
        for (const step of document.querySelectorAll('.create-steps li')) {
            const number = Number(step.dataset.step);
            step.dataset.state = number < stage ? 'done' : number === stage ? 'active' : 'pending';
        }
        document.querySelector('.create-steps').hidden = !isTTS || modelAction;
        retry.hidden = status !== 'error';
        referenceButton.hidden = isTTS || !referenceNeedsAttention();
        referenceButton.textContent = referenceReady() ? 'Run reference pass' : 'Get Cohere 2.0';
        if (referenceReady()) delete referenceButton.dataset.resourcePack;
        else referenceButton.dataset.resourcePack = 'reference';
        watch.hidden = modelAction || (isTTS ? !job?.audio_ids?.length || loadedAudio !== audioToken() : !job?.lesson || loadedLesson !== job.id);
        watch.textContent = isTTS ? 'Listen to audio' : 'Open video';
        if (isTTS && job?.audio_ids?.length) watch.href = audioURL();
        else if (job?.lesson) watch.href = watchURL(job.lesson);
        const background = document.querySelector('#create-background');
        background.textContent = active ? 'You can close this window. Processing will continue.' : modelReady() ? 'Closing this window keeps your model loaded' : '';
        background.hidden = !background.textContent;
    }

    function open(modeWanted) {
        mode = busy() ? 'job' : modeWanted || (mode === 'job' ? (lastAudio && isTTSJob() ? 'result' : 'create') : mode);
        showError('');
        render();
        if (!dialog.open) dialog.showModal();
        if (mode === 'create') {
            (creationType === 'tts' ? ttsText : asrTab).focus({preventScroll:true});
        }
        if (!connected) connect();
        else poll();
    }
    document.querySelector('#create-open').addEventListener('click', () => open());
    badge.addEventListener('click', () => {
        if (!busy() && session?.model) selectType('tts');
        open(job?.status === 'error' || referenceNeedsAttention() ? 'job' : undefined);
    });
    document.querySelector('#create-close').addEventListener('click', () => dialog.close());
    watch.addEventListener('click', () => dialog.close());
    listen.addEventListener('click', () => dialog.close());
    retry.addEventListener('click', () => {
        if (job?.asr_mode) form.elements['asr-mode'].value = job.asr_mode;
        mode = 'create';
        selectType(isTTSJob() ? 'tts' : 'asr');
        showError('');
        render();
    });
    document.querySelector('#tts-continue').addEventListener('click', () => {
        mode = 'create';
        selectType('tts');
        if (modelReady()) setModel(session.model);
        ttsText.value = '';
        saveDraft(); render(); ttsText.focus();
    });
    document.querySelector('#tts-change-model').addEventListener('click', () => {
        mode = 'create'; selectType('tts'); render();
        ttsForm.querySelector('input[name="tts-model"]:checked')?.focus();
    });
    function selectType(type) {
        if (busy()) return;
        creationType = type;
        for (const tab of [asrTab, ttsTab]) {
            const selected = tab === (type === 'tts' ? ttsTab : asrTab);
            tab.setAttribute('aria-selected', String(selected));
            tab.tabIndex = selected ? 0 : -1;
        }
        showError('');
        saveDraft();
        render();
    }
    asrTab.addEventListener('click', () => selectType('asr'));
    ttsTab.addEventListener('click', () => selectType('tts'));
    tabs.addEventListener('keydown', event => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
        event.preventDefault();
        const next = event.key === 'Home' ? 'asr' : event.key === 'End' ? 'tts' : creationType === 'asr' ? 'tts' : 'asr';
        selectType(next);
        (next === 'tts' ? ttsTab : asrTab).focus();
    });
    for (const input of [...ttsModel, ttsVoice, referenceVoice, ttsText]) input.addEventListener('input', () => { saveDraft(); render(); });
    referenceFile.addEventListener('change', () => {
        if (!referenceName.value.trim() && referenceFile.files[0])
            referenceName.value = referenceFile.files[0].name.replace(/\.wav$/i, '').slice(0, 80);
    });
    referenceForm.addEventListener('submit', async event => {
        event.preventDefault();
        if (!connected || busy() || uploadingReference || modelKey() === 'qwen3_design') return;
        const audio = referenceFile.files[0];
        if (!referenceName.value.trim() || !audio) {
            referenceStatus.textContent = 'Enter a voice name and select a WAV recording.';
            (!referenceName.value.trim() ? referenceName : referenceFile).focus();
            return;
        }
        if (audio.size > 16 * 1024 * 1024) {
            referenceStatus.textContent = 'Choose a WAV file up to 16 MiB.';
            return;
        }
        uploadingReference = true;
        referenceStatus.textContent = '';
        render();
        try {
            const fields = new URLSearchParams({name:referenceName.value.trim(), transcript:referenceTranscript.value.trim()});
            const voice = await fetch('/api/tts/reference-voices?' + fields, {
                method:'POST', headers:{'Content-Type':'application/octet-stream'}, body:audio,
            }).then(responseJSON);
            referenceVoice.add(new Option(voice.name, voice.id));
            referenceVoice.value = voice.id;
            referenceForm.reset();
            referenceEditor.open = false;
            saveDraft();
            if (!referenceEditor.hidden) referenceVoice.optionPicker?.button.focus();
        } catch (failure) {
            referenceStatus.textContent = failure.message;
        } finally {
            uploadingReference = false;
            render();
        }
    });
    voicePreset.addEventListener('input', () => {
        const preset = voicePresets?.find(item => item.name === voicePreset.value);
        if (preset) voiceInstruction.value = preset.instruction;
        saveDraft();
        render();
        if (voicePreset.value === 'Custom') voiceInstruction.focus();
    });
    voiceInstruction.addEventListener('input', () => {
        voicePreset.value = 'Custom';
        saveDraft();
        render();
    });
    function resetVideoHint() {
        delete drop.dataset.selected;
        document.querySelector('#create-file-name').textContent = macVideo ? 'Choose a video to move' : 'Drag and drop a video to upload';
        document.querySelector('#create-file-hint').textContent = windowsMove || macVideo
            ? 'The original moves to your library after the video is ready.' : 'Choose a file, or paste a copied video';
    }
    resetVideoHint();

    function selectFile(selected) {
        if (busy()) return;
        if (!selected) return;
        if (!/\.(mp4|webm|mkv|mov|avi|m4v|mpg|mpeg|wmv|ts|mts|m2ts|flv|ogv|3gp)$/i.test(selected.name)) {
            if (selected.native) {
                file = null;
                resetVideoHint();
                render();
            }
            showError('Choose a video file.');
            return;
        }
        file = selected;
        drop.dataset.selected = 'true';
        selectType('asr');
        urlInput.value = '';
        document.querySelector('#create-file-name').textContent = file.name;
        document.querySelector('#create-file-hint').textContent = new Intl.NumberFormat('en', {maximumFractionDigits:1}).format(file.size / 1024 / 1024)
            + (windowsMove || file.native ? ' MB · Original moves to your library' : ' MB · A copy goes to your library');
        showError('');
        render();
    }
    fileInput.addEventListener('change', () => selectFile(fileInput.files[0]));
    if (macVideo) {
        fileInput.addEventListener('click', event => {
            event.preventDefault();
            if (!busy()) macVideo.postMessage('select');
        });
        window.speakKingSelectedVideo = selected => selected.error ? showError(selected.error) : selectFile(selected);
    }
    urlInput.addEventListener('input', () => {
        if (urlInput.value.trim()) {
            file = null;
            fileInput.value = '';
            resetVideoHint();
        }
        showError('');
        render();
    });
    window.addEventListener('dragover', event => {
        if (!event.dataTransfer.types.includes('Files')) return;
        event.preventDefault();
        if (!macVideo && dialog.open && !busy()) drop.classList.add('drag-over');
    });
    window.addEventListener('dragleave', event => { if (!event.relatedTarget) drop.classList.remove('drag-over'); });
    window.addEventListener('drop', event => {
        if (!event.dataTransfer.files.length) return;
        event.preventDefault();
        drop.classList.remove('drag-over');
        if (document.querySelector('#library-home').hidden || busy()) return;
        open();
        if (macVideo) showError('Use Select video to move a file into your library.');
        else selectFile(event.dataTransfer.files[0]);
    });
    window.addEventListener('paste', event => {
        if (!event.clipboardData.files.length || document.querySelector('#library-home').hidden || busy()) return;
        event.preventDefault();
        open();
        if (macVideo) showError('Use Select video to move a file into your library.');
        else selectFile(event.clipboardData.files[0]);
    });

    async function responseJSON(response) {
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Could not add the video.');
        return data;
    }
    async function refreshJob() {
        const data = await fetch('/api/job', {cache:'no-store'}).then(responseJSON);
        const previous = job;
        job = data.job;
        session = data.session || null;
        if (!restored) {
            restored = true;
            if (session?.model) {
                setModel(job?.kind === 'tts_model' && job.model ? job.model : session.model);
                creationType = 'tts';
                if (!draft && job?.model === session.model) {
                    ttsText.value = job.texts?.join('\n') || '';
                    if (job.voice_design) {
                        voicePreset.value = job.voice_design.preset;
                        voiceInstruction.value = job.voice_design.instruction;
                    }
                }
            } else if (isTTSJob() && job.status === 'running') creationType = 'tts';
        }
        if (job?.kind === 'tts' && job.audio_ids?.length && loadedAudio !== audioToken()) {
            const entries = await fetch('/api/audio/' + job.audio_day, {cache:'no-store'}).then(responseJSON);
            if (entries.some(item => item.id === job.audio_ids[job.audio_ids.length - 1])) {
                loadedAudio = audioToken();
                lastAudio = {...job, model_name:models.find(item => item.id === job.model)?.name};
                window.dispatchEvent(new Event('listening:audio'));
            }
        }
        if (job?.status === 'complete' && (mode === 'job' || (!previous && session?.model))) {
            if (job.kind === 'tts') mode = lastAudio ? 'result' : 'create';
            else if (job.kind === 'tts_model') { mode = 'create'; creationType = 'tts'; }
            else if (job.kind === 'tts_unload') { mode = lastAudio ? 'result' : 'create'; creationType = 'tts'; }
        }
        if (job?.lesson && loadedLesson !== job.id) {
            const entries = await fetch('/api/catalog', {cache:'no-store'}).then(responseJSON);
            if (entries.some(item => item.folder === job.lesson)) {
                window.dispatchEvent(new CustomEvent('listening:catalog', {detail:entries}));
                loadedLesson = job.id;
            }
        }
        render();
        if (job?.lesson && loadedLesson === job.id && autoOpenId === job.id) {
            autoOpenId = '';
            dialog.close();
            location.hash = watchURL(job.lesson);
        }
        clearTimeout(pollTimer);
        if (busy() || session?.model) pollTimer = setTimeout(poll, busy() ? 1500 : 3000);
    }
    async function poll() {
        try { await refreshJob(); }
        catch {
            showError('Connection lost. Reopen IELTS Speak King to reconnect.');
            pollTimer = setTimeout(connect, 3000);
        }
    }
    async function connect() {
        try {
            const results = await Promise.all(['/api/health', '/api/tts/models', '/api/tts/presets', '/api/tts/reference-voices']
                .map(path => fetch(path, {cache:'no-store'}).then(responseJSON)));
            models = results[1];
            setReferenceVoices(results[3]);
            if (!voicePresets && !draft) {
                voicePreset.value = results[2].default.preset;
                voiceInstruction.value = results[2].default.instruction;
            }
            voicePresets = results[2].presets;
            const installed = models.find(model => model.available);
            if (!draft && !restored && installed && !modelAvailable()) setModel(installed.id);
            connected = true;
            showError('');
            await refreshJob();
        } catch {
            connected = false;
            render();
            showError('Open IELTS Speak King to connect to the app, then try again.');
        }
    }
    async function modelAction(action) {
        if (!connected || busy()) return;
        sending = true;
        pendingModelAction = action;
        creationType = 'tts';
        mode = 'job';
        showError(''); render();
        if (action === 'load') ttsText.focus();
        try {
            const data = await fetch('/api/tts/' + action, {method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify(action === 'load' ? {model:modelKey()} : {})}).then(responseJSON);
            job = data.job;
            session = data.session;
            if (action === 'unload' && session?.status === 'unloaded') mode = lastAudio ? 'result' : 'create';
        } catch (failure) {
            mode = lastAudio ? 'result' : 'create';
            showError(failure.message);
        } finally {
            sending = false;
            pendingModelAction = null;
            render();
        }
        await poll();
    }
    loadModel.addEventListener('click', () => modelAction('load'));
    referenceButton.addEventListener('click', async () => {
        if (!referenceReady() || !referenceNeedsAttention() || busy()) return;
        sending = true;
        showError('');
        render();
        try {
            const data = await fetch('/api/create/reference', {method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify({folder:job.lesson})}).then(responseJSON);
            job = data.job;
        } catch (failure) {
            showError(failure.message);
        } finally {
            sending = false;
            render();
        }
        await poll();
    });
    for (const button of unloadButtons) button.addEventListener('click', () => modelAction('unload'));
    function uploadVideo(selected, selection) {
        return new Promise((resolve, reject) => {
            const request = new XMLHttpRequest();
            request.open('POST', '/api/create/video?' + new URLSearchParams({name:selected.name, asr_mode:selection}));
            request.setRequestHeader('Content-Type', 'application/octet-stream');
            request.upload.addEventListener('progress', event => {
                if (event.lengthComputable) {
                    uploadPercent = Math.round(event.loaded / event.total * 100);
                    render();
                }
            });
            request.addEventListener('load', () => {
                try {
                    const data = JSON.parse(request.responseText);
                    if (request.status < 200 || request.status >= 300) throw new Error(data.error || 'Upload failed.');
                    resolve(data);
                } catch (error) { reject(error); }
            });
            request.addEventListener('error', () => reject(new Error('Video upload interrupted. Please try again.')));
            request.send(selected);
        });
    }
    function moveVideo(selected, selection) {
        return new Promise((resolve, reject) => {
            const finish = result => {
                clearTimeout(timeout);
                delete window.speakKingImportResult;
                if (result.error) reject(new Error(result.error));
                else resolve(result);
            };
            const timeout = setTimeout(() => finish({error:'The app did not respond to the video request.'}), 8000);
            window.speakKingImportResult = finish;
            try {
                if (selected.native) macVideo.postMessage('move');
                else webview.postMessageWithAdditionalObjects('speak-king:import-video:' + selection, [selected]);
            } catch {
                finish({error:'Select the original video file again.'});
            }
        });
    }
    form.addEventListener('change', event => {
        if (event.target.name === 'asr-mode') render();
    });
    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (!connected || busy() || !videoSourceReady() || (!file && !urlInput.value.trim())) return;
        if (!file && !urlInput.reportValidity()) return;
        const selection = asrMode();
        sending = true;
        job = null;
        mode = 'job';
        showError('');
        render();
        try {
            const data = file ? await (windowsMove || file.native ? moveVideo(file, selection) : uploadVideo(file, selection)) : await fetch('/api/create/url', {
                method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({url:urlInput.value.trim(), asr_mode:selection}),
            }).then(responseJSON);
            job = data.job;
            session = data.session || session;
            autoOpenId = job.id;
        } catch (error) {
            mode = 'create';
            showError(error.message);
        } finally {
            sending = false;
            uploadPercent = null;
            render();
        }
        await poll();
    });
    ttsForm.addEventListener('submit', async event => {
        event.preventDefault();
        if (!connected || busy() || ttsSubmit.disabled) return;
        creationType = 'tts';
        sending = true;
        job = null;
        mode = 'job';
        showError('');
        render();
        try {
            const payload = {model:modelKey(), text:ttsText.value};
            if (payload.model === 'qwen3_design') payload.voice_design = {preset:voicePreset.value, instruction:voiceInstruction.value};
            else payload.reference_voice = referenceVoice.value;
            const data = await fetch('/api/create/tts', {method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify(payload)}).then(responseJSON);
            job = data.job;
            session = data.session || session;
        } catch (failure) {
            mode = 'create';
            showError(failure.message);
        } finally {
            sending = false;
            render();
        }
        await poll();
    });
    try {
        const saved = JSON.parse(localStorage.getItem(draftKey));
        if (saved && ['chatterbox', 'qwen3'].includes(saved.model) && ['clone', 'design'].includes(saved.voice)) {
            draft = saved;
            ttsModel.value = saved.model;
            ttsVoice.value = saved.voice;
            if ([...voicePreset.options].some(option => option.value === saved.preset)) voicePreset.value = saved.preset;
            voiceInstruction.value = typeof saved.instruction === 'string' ? saved.instruction.slice(0, 2000) : '';
            ttsText.value = typeof saved.text === 'string' ? saved.text.slice(0, 10000) : '';
            creationType = saved.creationType === 'tts' ? 'tts' : 'asr';
        }
    } catch {}
    window.addEventListener('listening:audio-deleted', event => {
        if (!lastAudio?.audio_ids.includes(event.detail)) return;
        lastAudio = null;
        loadedAudio = '';
        if (mode === 'result') mode = 'create';
        render();
        poll();
    });
    window.addEventListener('hashchange', placeActions);
    window.addEventListener('listening:resources', event => {
        resources = event.detail;
        if (resources.models) models = resources.models;
        render();
    });
    placeActions();
    render();
    connect();
})();
