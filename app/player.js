const lessonData = JSON.parse(document.querySelector('#lesson-data').textContent);
const {words, cues} = lessonData;
const chapters = Array.isArray(lessonData.chapters) ? lessonData.chapters : [];
const player = document.querySelector('video');
const viewer = document.querySelector('#viewer');
const stage = document.querySelector('#media-stage');
const transport = document.querySelector('#transport');
const settingsMenu = document.querySelector('#settings-menu');
const container = document.querySelector('#words');
container.tabIndex = -1;
const recommendations = document.querySelector('#watch-recommendations');
const sidebar = document.querySelector('#lesson-sidebar');
const lessonPanel = document.querySelector('#lesson-panel');
const chapterList = document.querySelector('#chapter-list');
const chapterTab = document.querySelector('#chapters-tab');
const transcriptTab = document.querySelector('#transcripts-tab');
const chapterToggle = document.querySelector('#browse-toggle');
let sideView = 'transcripts';
let sideClosed = true;
const watchPage = viewer.closest('.watch-page');
const fallback = document.querySelector('#media-fallback');
const mediaPicker = fallback.querySelector('input');
let localVideoUrl;
player.addEventListener('error', () => { fallback.hidden = false; });
if (player.error) fallback.hidden = false;
player.addEventListener('loadedmetadata', () => { fallback.hidden = true; });
mediaPicker.addEventListener('change', () => {
    if (!mediaPicker.files.length) return;
    if (localVideoUrl) URL.revokeObjectURL(localVideoUrl);
    localVideoUrl = URL.createObjectURL(mediaPicker.files[0]);
    player.src = localVideoUrl;
});


const captionOverlay = document.querySelector('#local-captions');
const [englishCaption, vietnameseCaption] = captionOverlay.children;
const captionEnds = cues.map(cue => words[cue.endWord - 1].end);
const haveVietnamese = cues.some(cue => cue.vi.trim());
let captionMode = 'off';
let setCaptions;
let displayedCaption = null;
let pagedCaption = -1;
let captionPages = [];

function paginateCaption(text, count) {
    const tokens = text.trim().match(/\S+/g) ?? [];
    const pages = [];
    let start = 0;
    for (let page = 0; page < count; page++) {
        const remaining = count - page;
        const available = tokens.length - start;
        const ideal = start + Math.ceil(available / remaining);
        let end = ideal;
        if (remaining > 1 && available >= remaining) {
            const last = Math.min(ideal + 2, tokens.length - remaining + 1);
            for (let candidate = last; candidate >= Math.max(start + 1, ideal - 2); candidate--) {
                if (/[,.!?;:…]["”’)]?$/.test(tokens[candidate - 1])) {
                    end = candidate;
                    break;
                }
            }
        }
        pages.push({text: tokens.slice(start, end).join(' '), offset: start});
        start = end;
    }
    return pages;
}

function refreshCaption() {
    const now = player.currentTime * 1000;
    let lo = 0;
    let hi = cues.length;
    while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (captionEnds[mid] <= now) lo = mid + 1;
        else hi = mid;
    }
    const first = lo === 0 ? 0 : cues[lo - 1].endWord;
    const index = lo < cues.length && words[first].start <= now && player.readyState > 0 && !player.ended ? lo : -1;
    if (index !== pagedCaption) {
        pagedCaption = index;
        const cue = cues[index];
        captionPages = [];
        if (cue) {
            const vietnamese = cue.vi.trim();
            const englishWordCount = cue.en.trim().split(/\s+/).length;
            const count = Math.min(cue.endWord - first, englishWordCount,
                Math.max(1, Math.ceil(Math.max(cue.en.length, vietnamese.length) / 64)));
            const english = paginateCaption(cue.en, count);
            const translated = paginateCaption(vietnamese, count);
            captionPages = english.map((part, page) => ({
                start: words[first + Math.floor(part.offset * (cue.endWord - first) / englishWordCount)].start,
                en: part.text,
                vi: translated[page].text,
            }));
        }
    }
    const part = captionPages.findLast(page => page.start <= now) ?? null;
    if (part === displayedCaption) return;
    displayedCaption = part;
    englishCaption.textContent = captionMode === 'vi' ? '' : part?.en ?? '';
    vietnameseCaption.textContent = captionMode === 'en' ? '' : part?.vi ?? '';
    englishCaption.hidden = !englishCaption.textContent;
    vietnameseCaption.hidden = !vietnameseCaption.textContent;
    captionOverlay.hidden = englishCaption.hidden && vietnameseCaption.hidden;
}

function seek(ms) {
    player.currentTime = ms / 1000;
    update();
}

function seekToPercentKey(digit) {
    if (!Number.isInteger(digit) || digit < 0 || digit > 9 ||
        !Number.isFinite(player.duration) || player.duration <= 0) return false;
    seek(player.duration * digit * 100);
    return true;
}

function clock(ms) {
    const minutes = String(Math.floor(ms / 60000)).padStart(2, '0');
    const seconds = String(Math.floor(ms / 1000) % 60).padStart(2, '0');
    const hundredths = String(Math.floor((ms % 1000) / 10)).padStart(2, '0');
    return minutes + ':' + seconds + '.' + hundredths;
}

function mediaTime(value) {
    const seconds = Math.floor(Math.max(0, value || 0));
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor(seconds / 60) % 60;
    const tail = String(seconds % 60).padStart(2, '0');
    return hours ? hours + ':' + String(minutes).padStart(2, '0') + ':' + tail : minutes + ':' + tail;
}

const buttons = [];
const cueForWord = [];
const transcriptRows = [];
for (const [index, cue] of cues.entries()) {
    const first = index === 0 ? 0 : cues[index - 1].endWord;
    const start = words[first].start;
    const row = document.createElement('article');
    row.className = 'transcript-cue';
    row.id = cue.id;
    row.tabIndex = 0;
    row.setAttribute('aria-label', 'Transcript segment starting at ' + clock(start));
    row.addEventListener('click', event => {
        if (event.target.closest('button, a, input')) return;
        const selection = window.getSelection();
        if (selection && !selection.isCollapsed && row.contains(selection.anchorNode)) return;
        seekTranscript(first);
    });
    row.addEventListener('keydown', event => {
        if (event.target !== row || !['Enter', ' '].includes(event.key)) return;
        event.preventDefault();
        seekTranscript(first);
    });

    const timestamp = document.createElement('button');
    timestamp.type = 'button';
    timestamp.className = 'cue-time';
    const seconds = Math.floor(start / 1000);
    timestamp.textContent = Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
    timestamp.title = 'Seek to ' + clock(start);
    timestamp.addEventListener('click', () => seekTranscript(first));

    const english = document.createElement('p');
    english.className = 'cue-en';
    english.lang = 'en';
    english.append(timestamp, ' ');
    for (let i = first; i < cue.endWord; i++) {
        const word = words[i];
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = word.text;
        button.title = clock(word.start);
        button.addEventListener('click', () => seekTranscript(i));
        if (i > first && !word.text.startsWith('-')) english.append(' ');
        english.append(button);
        buttons.push(button);
        cueForWord.push(row);
    }

    const vietnamese = document.createElement('p');
    vietnamese.className = 'cue-vi';
    vietnamese.lang = 'vi';
    vietnamese.textContent = cue.vi;
    vietnamese.hidden = !cue.vi;

    row.append(english, vietnamese);
    container.append(row);
    transcriptRows.push(row);
}
let active = -1;
let frame = 0;
const wordFadeMs = 1000;
const transcriptSearch = document.createElement('form');
transcriptSearch.className = 'transcript-search';
transcriptSearch.setAttribute('role', 'search');
transcriptSearch.setAttribute('aria-label', 'Search transcript');
transcriptSearch.innerHTML = '<input type="search" placeholder="Search transcript" aria-label="Search transcript" aria-controls="words">'
    + '<button type="button" aria-label="Clear transcript search" hidden>×</button>';
container.before(transcriptSearch);
const [searchInput, clearSearch] = transcriptSearch.children;
const searchStatus = document.createElement('p');
searchStatus.className = 'transcript-search-status';
searchStatus.setAttribute('role', 'status');
searchStatus.hidden = true;
container.append(searchStatus);

const transcriptFooter = document.createElement('div');
transcriptFooter.className = 'transcript-footer';
const jumpToPresent = document.createElement('button');
jumpToPresent.type = 'button';
jumpToPresent.textContent = 'Sync to video time';
jumpToPresent.setAttribute('aria-controls', 'words');
transcriptFooter.append(jumpToPresent);
container.after(transcriptFooter);

let followingTranscript = true;
let followedScrollTop = 0;
const searchText = text => text.normalize('NFKC').trim().replace(/\s+/g, ' ').toLocaleLowerCase();
const searchableCues = cues.map(cue => [searchText(cue.en), searchText(cue.vi)]);
let transcriptQuery = '';
function setTranscriptFollowing(following) {
    followingTranscript = following;
    jumpToPresent.setAttribute('aria-disabled', String(following));
    jumpToPresent.hidden = following || Boolean(transcriptQuery);
}
setTranscriptFollowing(true);

function filterTranscript(query) {
    transcriptQuery = searchText(query);
    let matches = 0;
    transcriptRows.forEach((row, index) => {
        row.hidden = Boolean(transcriptQuery) && !searchableCues[index].some(text => text.includes(transcriptQuery));
        if (!row.hidden) matches++;
    });
    searchStatus.hidden = matches > 0 || !transcriptQuery;
    searchStatus.textContent = searchStatus.hidden ? '' : 'No matching transcript segments.';
    container.scrollTop = 0;
    setTranscriptFollowing(!transcriptQuery);
}

function clearTranscriptSearch() {
    searchInput.value = '';
    clearSearch.hidden = true;
    filterTranscript('');
}

transcriptSearch.addEventListener('submit', event => {
    event.preventDefault();
    if (searchInput.value.trim()) filterTranscript(searchInput.value);
    else if (transcriptQuery) {
        clearTranscriptSearch();
        syncTranscriptToPlayhead();
    }
});
searchInput.addEventListener('input', () => { clearSearch.hidden = !searchInput.value && !transcriptQuery; });
clearSearch.addEventListener('click', () => {
    clearTranscriptSearch();
    syncTranscriptToPlayhead();
    searchInput.focus({preventScroll:true});
});

function transcriptWasScrolled() {
    const maxScroll = Math.max(0, container.scrollHeight - container.clientHeight);
    const current = Math.max(0, Math.min(container.scrollTop, maxScroll));
    return Math.abs(current - Math.min(followedScrollTop, maxScroll)) > 1;
}

function followTranscriptWord(button, center = false) {
    const height = container.clientHeight;
    if (!followingTranscript || lessonPanel.inert || !button || !height || container.scrollHeight <= height) return;
    if (transcriptWasScrolled()) {
        setTranscriptFollowing(false);
        return;
    }
    const top = container.getBoundingClientRect().top + container.clientTop;
    const bounds = button.getBoundingClientRect();
    const midpoint = top + height / 2;
    const wordCenter = bounds.top + bounds.height / 2;
    if (center || wordCenter > midpoint || bounds.top < top) {
        container.scrollTop += wordCenter - midpoint;
        followedScrollTop = container.scrollTop;
    }
}

container.addEventListener('scroll', () => {
    if (container.hidden || lessonPanel.inert) return;
    // Ignore the position written by playback and the browser clamping it on resize.
    if (transcriptWasScrolled()) setTranscriptFollowing(false);
}, {passive:true});

function resumeTranscriptAt(index) {
    followedScrollTop = container.scrollTop;
    setTranscriptFollowing(true);
    followTranscriptWord(buttons[index], true);
}

function seekTranscript(index) {
    if (transcriptQuery) clearTranscriptSearch();
    seek(words[index].start);
    resumeTranscriptAt(index);
}

function syncTranscriptToPlayhead() {
    const time = Math.round(player.currentTime * 1000);
    resumeTranscriptAt(Math.max(0, words.findLastIndex(({start}) => start <= time)));
}

jumpToPresent.addEventListener('click', () => {
    if (followingTranscript) return;
    syncTranscriptToPlayhead();
    container.focus({preventScroll:true});
});

function update() {
    if (captionMode === 'off') return;
    if (captionMode !== 'transcript') {
        refreshCaption();
        return;
    }
    const time = Math.round(player.currentTime * 1000);
    const lastStarted = player.ended ? -1 : words.findLastIndex(({start}) => start <= time);
    const elapsedAfterWord = lastStarted < 0 ? wordFadeMs : Math.max(0, time - words[lastStarted].end);
    const next = elapsedAfterWord < wordFadeMs ? lastStarted : -1;
    if (next >= 0) {
        buttons[next].style.setProperty('--word-glow', 1 - elapsedAfterWord / wordFadeMs);
    }
    if (next === active) return;
    const previousCue = cueForWord[active];
    const nextCue = cueForWord[next];
    if (previousCue !== nextCue) {
        previousCue?.removeAttribute('data-active');
        nextCue?.setAttribute('data-active', '');
    }
    if (active >= 0) {
        buttons[active].removeAttribute('aria-current');
        buttons[active].style.removeProperty('--word-glow');
    }
    if (next >= 0) {
        const button = buttons[next];
        button.setAttribute('aria-current', 'true');
        followTranscriptWord(button);
    }
    active = next;
}
function tick() {
    update();
    if (!player.paused && !player.ended) frame = requestAnimationFrame(tick);
}
player.addEventListener('play', () => {
    cancelAnimationFrame(frame);
    tick();
});
for (const event of ['loadedmetadata', 'seeking', 'seeked', 'timeupdate', 'pause', 'ended', 'emptied']) {
    player.addEventListener(event, update);
}

{
    const video = player;
    const play = document.querySelector('#play-toggle');
    const mute = document.querySelector('#mute-toggle');
    const seekBar = document.querySelector('#scrub');
    const volume = document.querySelector('#volume');
    const volumeControls = volume.closest('.volume-controls');
    const leading = volumeControls.closest('.transport-leading');
    const elapsed = document.querySelector('#elapsed');
    const elapsedCurrent = document.querySelector('#elapsed-current');
    const elapsedTotal = document.querySelector('#elapsed-total');
    const timeline = seekBar.parentElement;
    const chapterTitle = document.querySelector('#browse-toggle span');
    const quality = document.querySelector('#quality-mark');
    const feedback = document.querySelector('#playback-feedback');
    let feedbackAnimation;
    let clickTimer;
    let remaining = false;
    let audibleVolume = video.volume || 1;
    const label = (control, text) => {
        if (control.getAttribute('aria-label') !== text) control.setAttribute('aria-label', text);
    };
    function syncVolume() {
        const silent = video.muted || video.volume === 0;
        const level = silent ? 0 : video.volume;
        const sound = silent ? 'muted' : level < .5 ? 'low' : 'high';
        label(mute, silent ? 'Unmute' : 'Mute');
        if (mute.dataset.sound !== sound) mute.dataset.sound = sound;
        if (Number(volume.value) !== level) volume.value = level;
        volume.style.setProperty('--volume-level', level * 100 + '%');
        if (video.volume > 0) audibleVolume = video.volume;
    }
    function syncTransport() {
        const duration = Number.isFinite(video.duration) ? video.duration : 0;
        const playing = !video.paused && !video.ended;
        label(play, playing ? 'Pause' : 'Play');
        seekBar.disabled = !duration;
        seekBar.max = duration || 1;
        if (!seekBar.hasAttribute('data-dragging')) {
            seekBar.value = video.currentTime;
            timeline.style.setProperty('--playhead', duration ? Math.min(100, video.currentTime / duration * 100) + '%' : '0%');
        }
        const title = chapters.findLast(chapter => chapter.start_ms <= video.currentTime * 1000)?.title ?? 'Chapters';
        if (chapterTitle.textContent !== title) chapterTitle.textContent = title;
        seekBar.setAttribute('aria-valuetext', mediaTime(video.currentTime));
        elapsedCurrent.textContent = remaining ? '−' + mediaTime(Math.ceil(duration - video.currentTime)) : mediaTime(video.currentTime);
        elapsedTotal.textContent = ' / ' + mediaTime(duration);
        elapsed.disabled = !duration;
        quality.hidden = !(video.videoHeight >= 720);
    }
    function togglePlayback() {
        if (video.paused || video.ended) {
            const animation = feedbackAnimation;
            video.play().catch(() => {
                if (feedbackAnimation === animation) animation?.cancel();
                syncTransport();
            });
        } else {
            video.pause();
        }
    }
    function showPlaybackFeedback() {
        const willPlay = video.paused || video.ended;
        const icon = play.querySelector(willPlay ? '[data-primary]' : '[data-alternate]');
        feedbackAnimation?.cancel();
        feedback.replaceChildren(icon.cloneNode(true));
        feedback.dataset.state = willPlay ? 'playing' : 'paused';
        const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        feedbackAnimation = reducedMotion
            ? feedback.animate([{opacity: 1}, {opacity: 1}], {duration: 450})
            : feedback.animate([
                {opacity: 1, scale: .87},
                {opacity: 1, scale: 1, offset: .14},
                {opacity: 1, scale: 1, offset: .68},
                {opacity: 0, scale: 1.08},
            ], {duration: 720, easing: 'ease-out', fill: 'backwards'});
    }
    play.addEventListener('click', event => {
        window.clearTimeout(clickTimer);
        if (event.detail === 0) showPlaybackFeedback();
        togglePlayback();
    });
    video.addEventListener('click', event => {
        if (!settingsMenu.inert) return;
        window.clearTimeout(clickTimer);
        if (event.detail <= 1) {
            showPlaybackFeedback();
            clickTimer = window.setTimeout(togglePlayback, 200);
        }
    });
    video.addEventListener('dblclick', event => {
        event.preventDefault();
        window.clearTimeout(clickTimer);
        feedbackAnimation?.cancel();
        document.querySelector('#fullscreen').click();
    });
    elapsed.addEventListener('click', () => {
        remaining = !remaining;
        elapsed.setAttribute('aria-label', remaining ? 'Show elapsed time' : 'Show time remaining');
        syncTransport();
    });
    mute.addEventListener('click', () => {
        if (video.volume === 0) {
            video.volume = audibleVolume;
            video.muted = false;
        } else {
            video.muted = !video.muted;
        }
        syncVolume();
    });
    volume.addEventListener('input', () => {
        video.volume = Number(volume.value);
        video.muted = false;
        syncVolume();
    });
    volumeControls.addEventListener('pointerenter', event => {
        if (event.pointerType !== 'touch') volumeControls.setAttribute('data-volume-hover', '');
    });
    leading.addEventListener('pointerleave', event => {
        if (event.pointerType !== 'touch') volumeControls.removeAttribute('data-volume-hover');
    });
    document.addEventListener('pointerdown', event => {
        if (event.pointerType === 'touch') {
            volumeControls.toggleAttribute('data-volume-hover', volumeControls.contains(event.target));
        }
    });
    seekBar.addEventListener('input', () => { video.currentTime = Number(seekBar.value); });
    for (const name of ['loadedmetadata', 'durationchange', 'emptied', 'play', 'pause',
                        'ended', 'timeupdate', 'seeking', 'ratechange', 'progress']) {
        video.addEventListener(name, syncTransport);
    }
    video.addEventListener('volumechange', syncVolume);
    syncVolume();
    syncTransport();
    video.controls = false;
    transport.hidden = false;
}

const revealControls = (() => {
    const video = player;
    const timeline = document.querySelector('#timeline');
    const range = document.querySelector('#scrub');
    const preview = document.querySelector('#seek-preview');
    const frame = preview.querySelector('canvas');
    const stamp = preview.querySelector('.seek-time');
    const previewChapter = preview.querySelector('.seek-chapter');
    const hint = preview.querySelector('span');
    const ctx = frame.getContext('2d');
    const stagePreview = document.createElement('canvas');
    stagePreview.id = 'scrub-stage-preview';
    stagePreview.setAttribute('aria-hidden', 'true');
    video.after(stagePreview);
    const stagePreviewContext = stagePreview.getContext('2d');
    const activity = document.querySelector('#replay-activity');
    const activityContext = activity.getContext('2d');
    const viewed = new Float32Array(48);
    const decoder = document.createElement('video');
    decoder.muted = true;
    decoder.playsInline = true;
    decoder.preload = 'metadata';
    let requested = 0;
    let loadedSource = '';
    let previewRequest = 0;
    let drag = null;
    let chapterDuration = 0;
    let segments = [];
    let hoveredSegment;
    let previousSample = null;
    const bound = (value, min, max) => Math.min(max, Math.max(min, value));

    const chapterTrack = document.createElement('div');
    chapterTrack.className = 'chapter-track';
    chapterTrack.setAttribute('aria-hidden', 'true');
    timeline.insertBefore(chapterTrack, range);
    function syncChapters() {
        const duration = Number.isFinite(video.duration) ? video.duration : 0;
        if (duration === chapterDuration) return;
        chapterDuration = duration;
        hoveredSegment = undefined;
        timeline.removeAttribute('data-hover-playhead');
        const starts = chapters.map(chapter => chapter.start_ms / 1000)
            .filter(start => Number.isFinite(start) && start > 0 && start < duration);
        const boundaries = [0, ...new Set(starts.sort((a, b) => a - b)), duration];
        segments = duration && chapters.length ? boundaries.slice(0, -1).map((start, index) => {
            const element = document.createElement('span');
            const end = boundaries[index + 1];
            const fraction = (end - start) / duration;
            element.style.setProperty('--chapter-start', start / duration * 100 + '%');
            element.style.setProperty('--chapter-width', fraction * 100 + '%');
            element.style.setProperty('--chapter-scale', 1 / fraction);
            return {start, fraction, element};
        }) : [];
        if (segments.length) {
            chapterTrack.style.setProperty('--chapter-gap-fraction', Math.min(...segments.map(segment => segment.fraction)) * .24);
        }
        chapterTrack.replaceChildren(...segments.map(segment => segment.element));
        timeline.toggleAttribute('data-chapters', segments.length > 0);
    }
    video.addEventListener('loadedmetadata', syncChapters);
    video.addEventListener('durationchange', syncChapters);
    syncChapters();
    function syncHoverPlayhead() {
        const playhead = segments.findLast(item => item.start <= (drag?.time ?? video.currentTime));
        timeline.toggleAttribute('data-hover-playhead', Boolean(hoveredSegment && hoveredSegment === playhead));
    }
    video.addEventListener('timeupdate', syncHoverPlayhead);

    video.addEventListener('timeupdate', () => {
        const now = video.currentTime;
        const from = previousSample;
        previousSample = video.paused || video.seeking ? null : now;
        const width = video.duration / viewed.length;
        if (previousSample === null || from === null || !Number.isFinite(width) || width <= 0 ||
            now <= from || now - from > Math.max(1.5, video.playbackRate)) return;
        for (let i = Math.floor(from / width); i < viewed.length && i * width < now; i++) {
            viewed[i] += Math.min(now, (i + 1) * width) - Math.max(from, i * width);
        }
    });
    video.addEventListener('seeking', () => { previousSample = null; });
    video.addEventListener('emptied', () => {
        viewed.fill(0);
        previousSample = null;
        hidePreview();
        syncChapters();
    });

    function showActivity(duration) {
        const width = duration / viewed.length;
        const scale = activity.width / viewed.length;
        const highest = Math.max(...viewed) / width;
        activity.hidden = !activityContext || highest < 1.2;
        if (activity.hidden) return;
        activityContext.clearRect(0, 0, activity.width, activity.height);
        activityContext.fillStyle = '#ffffff';
        activityContext.globalAlpha = .66;
        viewed.forEach((value, index) => {
            const times = value / width;
            if (times < 1.2) return;
            const height = Math.max(3, (times - 1) / (highest - 1) * activity.height);
            activityContext.fillRect(index * scale, activity.height - height, scale - 1, height);
        });
    }

    function drawPreview() {
        if (!preview.hasAttribute('data-open') || !ctx || decoder.seeking ||
            decoder.readyState < 2 || !decoder.videoWidth) return;
        try {
            const scale = Math.min(frame.width / decoder.videoWidth, frame.height / decoder.videoHeight);
            const width = decoder.videoWidth * scale;
            const height = decoder.videoHeight * scale;
            ctx.clearRect(0, 0, frame.width, frame.height);
            ctx.drawImage(decoder, (frame.width - width) / 2, (frame.height - height) / 2, width, height);
            frame.setAttribute('data-ready', '');
            if (drag && stagePreviewContext) {
                const stageScale = Math.min(1, 640 / Math.max(decoder.videoWidth, decoder.videoHeight));
                const previewWidth = Math.max(1, Math.round(decoder.videoWidth * stageScale));
                const previewHeight = Math.max(1, Math.round(decoder.videoHeight * stageScale));
                if (stagePreview.width !== previewWidth) stagePreview.width = previewWidth;
                if (stagePreview.height !== previewHeight) stagePreview.height = previewHeight;
                stagePreviewContext.drawImage(decoder, 0, 0, previewWidth, previewHeight);
                stage.setAttribute('data-scrub-preview', '');
            }
        } catch {
            frame.removeAttribute('data-ready');
            stage.removeAttribute('data-scrub-preview');
        }
    }
    function queuePreview() {
        if (previewRequest || !ctx || decoder.seeking || decoder.readyState < 1) return;
        previewRequest = requestAnimationFrame(() => {
            previewRequest = 0;
            if (!preview.hasAttribute('data-open') || decoder.seeking || decoder.readyState < 1) return;
            const target = Math.min(requested, Math.max(0, decoder.duration - .02));
            if (!Number.isFinite(target)) return;
            if (Math.abs(decoder.currentTime - target) < .05) drawPreview();
            else decoder.currentTime = target;
        });
    }
    function previewFrameReady() {
        // Paint every completed frame, then seek to the latest pointer position.
        drawPreview();
        queuePreview();
    }
    decoder.addEventListener('seeked', previewFrameReady);
    decoder.addEventListener('loadedmetadata', queuePreview);
    decoder.addEventListener('loadeddata', previewFrameReady);
    decoder.addEventListener('error', () => {
        frame.removeAttribute('data-ready');
        stage.removeAttribute('data-scrub-preview');
    });
    function hidePreview() {
        preview.removeAttribute('data-open');
        timeline.removeAttribute('data-peeking');
        timeline.removeAttribute('data-hover-playhead');
        hoveredSegment?.element.removeAttribute('data-hover');
        hoveredSegment = undefined;
        stage.removeAttribute('data-scrub-preview');
        activity.hidden = true;
        cancelAnimationFrame(previewRequest);
        previewRequest = 0;
    }
    function position(clientX) {
        const box = range.getBoundingClientRect();
        const track = chapterTrack.getBoundingClientRect();
        const radius = Math.min((box.width - track.width) / 2, box.width / 4);
        return bound((clientX - box.left - radius) / (box.width - 2 * radius || 1), 0, 1);
    }
    function displayAt(seconds) {
        const duration = video.duration;
        if (!Number.isFinite(duration) || duration <= 0 || video.error) return;
        requested = bound(seconds, 0, Math.max(0, duration - .02));
        const source = video.currentSrc || video.src;
        if (source !== loadedSource) {
            loadedSource = source;
            frame.removeAttribute('data-ready');
            stage.removeAttribute('data-scrub-preview');
            if (ctx) ctx.clearRect(0, 0, frame.width, frame.height);
            decoder.src = source;
        }
        preview.setAttribute('data-open', '');
        timeline.setAttribute('data-peeking', '');
        stamp.textContent = mediaTime(seconds);
        const chapter = chapters.findLast(item => item.start_ms <= seconds * 1000);
        previewChapter.textContent = chapter?.title ?? '';
        previewChapter.hidden = !previewChapter.textContent;
        const segment = segments.findLast(item => item.start <= seconds);
        if (hoveredSegment !== segment) {
            hoveredSegment?.element.removeAttribute('data-hover');
            segment?.element.setAttribute('data-hover', '');
            hoveredSegment = segment;
        }
        syncHoverPlayhead();
        const index = Math.min(viewed.length - 1, Math.floor(seconds / duration * viewed.length));
        const revisited = viewed[index] / (duration / viewed.length) >= 1.2;
        hint.textContent = drag?.precise ? 'Precise seeking'
            : !drag && revisited ? 'Replayed here' : '⌃ Pull up for precise seeking';
        hint.hidden = !hint.textContent;
        showActivity(duration);
        const fraction = seconds / duration;
        timeline.style.setProperty('--preview-progress', fraction * 100 + '%');
        timeline.style.setProperty('--preview-position', `calc(${fraction * 100}% + var(--scrub-thumb-size) * ${0.5 - fraction})`);
        queuePreview();
    }
    function updateDrag(event) {
        if (!drag || drag.id !== event.pointerId) return;
        if (!drag.precise && drag.y - event.clientY >= 34) {
            drag.precise = true;
            drag.anchorX = event.clientX;
            drag.anchorTime = drag.time;
        }
        const duration = video.duration;
        drag.time = drag.precise
            ? bound(drag.anchorTime + (event.clientX - drag.anchorX) * Math.min(90, duration * .22) / Math.max(1, range.clientWidth), 0, duration)
            : position(event.clientX) * duration;
        range.value = drag.time;
        timeline.style.setProperty('--playhead', drag.time / duration * 100 + '%');
        displayAt(drag.time);
    }
    range.addEventListener('pointerdown', event => {
        if (range.disabled || event.button !== 0) return;
        event.preventDefault();
        range.setAttribute('data-pointer-focus', '');
        range.focus({preventScroll: true});
        range.setPointerCapture(event.pointerId);
        drag = {id: event.pointerId, y: event.clientY, time: position(event.clientX) * video.duration};
        range.dataset.dragging = '';
        updateDrag(event);
    });
    for (const event of ['keydown', 'blur']) {
        range.addEventListener(event, () => range.removeAttribute('data-pointer-focus'));
    }
    range.addEventListener('pointermove', event => {
        if (range.disabled || !Number.isFinite(video.duration)) return;
        if (drag) updateDrag(event);
        else if (event.pointerType !== 'touch') displayAt(position(event.clientX) * video.duration);
    });
    range.addEventListener('pointerenter', event => {
        if (!range.disabled && event.pointerType !== 'touch') displayAt(position(event.clientX) * video.duration);
    });
    range.addEventListener('pointerleave', () => { if (!drag) hidePreview(); });
    function endDrag(event, commit) {
        if (!drag || drag.id !== event.pointerId) return;
        if (commit) {
            updateDrag(event);
            video.currentTime = drag.time;
        }
        drag = null;
        delete range.dataset.dragging;
        hidePreview();
        video.dispatchEvent(new Event('timeupdate'));
    }
    range.addEventListener('pointerup', event => endDrag(event, true));
    range.addEventListener('pointercancel', event => endDrag(event, false));
    range.addEventListener('lostpointercapture', event => endDrag(event, false));

    const tooltip = document.querySelector('#control-tip');
    const shortcuts = {'play-toggle':'K', 'mute-toggle':'M', fullscreen:'F', 'cc-toggle':'C'};
    const tipLabels = {'cc-toggle':'Subtitles/closed captions', 'browse-toggle':'View chapter'};
    const tipControls = '.transport-row button:not(#elapsed), #volume';
    let pointerControl;
    let tipControl;
    let tipTimer;
    let controlsTimer;
    let adjustingControl = null;
    let pointerInVideo = stage.matches(':hover') ? true : null;
    function hideControls() {
        if ((pointerInVideo === null && (video.paused || video.ended)) ||
            adjustingControl !== null || drag || !settingsMenu.inert ||
            transport.querySelector(':focus-visible')) return;
        transport.setAttribute('data-idle', '');
        refreshTip();
        hidePreview();
    }
    function reveal() {
        transport.removeAttribute('data-idle');
        window.clearTimeout(controlsTimer);
        if (pointerInVideo !== null || !video.paused) {
            controlsTimer = window.setTimeout(hideControls, pointerInVideo === true ? 500 : 1900);
        }
    }
    function syncControls() {
        if (pointerInVideo === false && settingsMenu.inert) hideControls();
        else reveal();
    }
    for (const name of ['pointerenter', 'pointermove', 'pointerdown']) {
        stage.addEventListener(name, event => {
            pointerInVideo = event.pointerType === 'touch' ? null : true;
            reveal();
        });
    }
    stage.addEventListener('pointerleave', event => {
        if (event.pointerType === 'touch') return;
        pointerInVideo = false;
        hideControls();
    });
    stage.addEventListener('focusin', reveal);
    stage.addEventListener('focusout', () => queueMicrotask(syncControls));
    for (const name of ['play', 'pause', 'ended', 'emptied']) video.addEventListener(name, syncControls);
    transport.addEventListener('pointerdown', event => {
        if (event.button === 0 && event.target.matches('input[type="range"]')) {
            adjustingControl = event.pointerId;
        }
    });
    function finishAdjustingControl(event) {
        if (event.pointerId !== adjustingControl) return;
        adjustingControl = null;
        syncControls();
    }
    for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) {
        document.addEventListener(event, finishAdjustingControl);
    }
    reveal();
    function showTip(control) {
        const description = tipLabels[control.id] || control.getAttribute('aria-label') || control.textContent.trim();
        const key = shortcuts[control.id] || '';
        if (tooltip.textContent !== description + key) {
            tooltip.textContent = description;
            if (key) {
                const badge = document.createElement('kbd');
                badge.textContent = key;
                tooltip.append(badge);
            }
        }
        const base = stage.getBoundingClientRect();
        const rect = control.getBoundingClientRect();
        const half = tooltip.offsetWidth / 2 + 4;
        const center = rect.left + rect.width / 2 - base.left;
        tooltip.style.left = `clamp(${half}px, ${center}px, calc(100% - ${half}px))`;
        tooltip.style.bottom = (base.bottom - Math.min(transport.getBoundingClientRect().top, rect.top) + 8) + 'px';
        tooltip.setAttribute('data-open', '');
    }
    function refreshTip() {
        const candidate = pointerControl || transport.querySelector(':focus-visible');
        const next = settingsMenu.inert && !transport.hasAttribute('data-idle') && candidate?.matches(tipControls)
            ? candidate : null;
        if (next === tipControl) {
            if (next && tooltip.hasAttribute('data-open')) showTip(next);
            return;
        }
        window.clearTimeout(tipTimer);
        tooltip.removeAttribute('data-open');
        tipControl = next;
        if (next) tipTimer = window.setTimeout(() => showTip(next), 130);
    }
    for (const control of transport.querySelectorAll('.transport-row button, #volume, #scrub')) {
        control.addEventListener('pointerenter', event => {
            if (event.pointerType === 'touch') return;
            pointerControl = control;
            refreshTip();
        });
        control.addEventListener('pointerleave', () => {
            if (pointerControl === control) pointerControl = null;
            refreshTip();
        });
    }
    transport.addEventListener('focusin', refreshTip);
    transport.addEventListener('focusout', () => queueMicrotask(refreshTip));
    const tipUpdates = new MutationObserver(refreshTip);
    tipUpdates.observe(transport, {subtree: true, attributes: true, attributeFilter: ['aria-label']});
    tipUpdates.observe(settingsMenu, {attributes: true, attributeFilter: ['inert']});
    document.addEventListener('keydown', event => {
        if (event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey ||
            event.target?.closest?.('textarea, select, [contenteditable], dialog, #settings-menu') ||
            !stage.getClientRects().length) return;
        const input = event.target?.closest?.('input');
        if (!event.repeat && (!input || input.type === 'range') && /^[0-9]$/.test(event.key) &&
            seekToPercentKey(Number(event.key))) {
            event.preventDefault();
            reveal();
            return;
        }
        if (input) return;
        const skip = {KeyJ:-10, KeyL:10, ArrowLeft:-5, ArrowRight:5}[event.code];
        if (skip && Number.isFinite(video.duration)) {
            event.preventDefault();
            reveal();
            video.currentTime = bound(video.currentTime + skip, 0, video.duration);
            return;
        }
        if (event.code === 'Space') {
            if (event.target?.closest?.('a, button:not(#play-toggle), summary')) return;
            event.preventDefault();
        }
        if (event.repeat) return;
        if (event.code === 'KeyV' && haveVietnamese && !container.hidden && !lessonPanel.inert) {
            event.preventDefault();
            container.toggleAttribute('data-hide-vietnamese');
            followTranscriptWord(buttons[active]);
            return;
        }
        const target = {Space:'play-toggle', KeyK:'play-toggle', KeyM:'mute-toggle', KeyF:'fullscreen', KeyC:'cc-toggle'}[event.code];
        const control = target && document.getElementById(target);
        if (!control || control.hidden || control.disabled) return;
        event.preventDefault();
        reveal();
        control.click();
    });
    return syncControls;
})();

{
    const video = player;
    const gear = document.querySelector('#settings-toggle');
    const menu = settingsMenu;
    const cc = document.querySelector('#cc-toggle');
    const captionNotice = document.createElement('output');
    captionNotice.id = 'caption-notice';
    captionNotice.hidden = true;
    stage.append(captionNotice);
    const tint = document.createElement('canvas');
    tint.id = 'ambient-glow';
    tint.width = 96;
    tint.height = 54;
    tint.setAttribute('aria-hidden', 'true');
    stage.prepend(tint);
    const tintContext = tint.getContext('2d', {alpha: false});
    let desktopCaption = false;
    try { desktopCaption = window.parent !== window && window.parent.speakKingDesktop === true; } catch {}
    const captionSample = document.createElement('canvas');
    captionSample.width = 25;
    captionSample.height = 1;
    const captionContext = desktopCaption ? captionSample.getContext('2d', {alpha: false, willReadFrequently: true}) : null;
    const reduceAmbientMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const requestAmbientFrame = video.requestVideoFrameCallback?.bind(video) ?? window.requestAnimationFrame.bind(window);
    const cancelAmbientFrame = video.cancelVideoFrameCallback?.bind(video) ?? window.cancelAnimationFrame.bind(window);
    const settingLabels = {
        off:'Off', end:'End of video', transcript:'Scrolling transcript',
        en:'English', vi:'Vietnamese', both:'English + Vietnamese',
    };
    const speedPresets = [1, 1.25, 1.5, 2, 3];
    const speedLimits = {min: .25, max: 3, step: .05};
    let panel = 'main';
    let lastCaptions = 'en';
    let captionNoticeTimer;
    let sleep = 'off';
    let sleepJob;
    let paintedAt = -Infinity;
    let captionPaintedAt = -Infinity;
    let captionPalette;
    let ambientFrame = null;
    let syncSpeedPanel = null;
    let menuMotion = [];
    const reducedMenuMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

    setCaptions = (choice) => {
        captionMode = choice;
        if (choice === 'transcript' || choice === 'off') {
            sideView = 'transcripts';
            sideClosed = choice === 'off';
        }
        displayedCaption = null;
        captionOverlay.hidden = true;
        const subtitles = choice !== 'transcript' && choice !== 'off';
        if (subtitles) lastCaptions = choice;
        cc.setAttribute('aria-pressed', String(subtitles));
        syncSidePanel();
        window.clearTimeout(captionNoticeTimer);
        captionNotice.hidden = !subtitles;
        if (subtitles) {
            captionNotice.textContent = settingLabels[choice] + ' captions';
            captionNoticeTimer = window.setTimeout(() => { captionNotice.hidden = true; }, 1200);
        }
        update();
    };
    cc.addEventListener('click', () => setCaptions(['transcript', 'off'].includes(captionMode) ? lastCaptions : 'transcript'));
    function openTranscripts() {
        sideClosed = false;
        sideView = 'transcripts';
        if (captionMode !== 'transcript') setCaptions('transcript');
        else syncSidePanel();
    }
    transcriptTab.addEventListener('click', openTranscripts);

    function setSleep(choice) {
        window.clearTimeout(sleepJob);
        sleep = choice;
        if (typeof choice === 'number') sleepJob = window.setTimeout(() => {
            video.pause();
            sleep = 'off';
            refreshMenu();
        }, choice * 60000);
    }

    function sendCaptionPalette(colors) {
        const key = colors.join(',');
        if (key === captionPalette) return;
        captionPalette = key;
        window.parent.postMessage({type:'listening:ambient-caption', path:location.pathname, colors}, location.origin);
    }

    function updateCaptionAmbient(force = false) {
        if (!captionContext) return;
        const now = performance.now();
        if (!force && now - captionPaintedAt < 150) return;
        captionPaintedAt = now;
        const bounds = stage.getBoundingClientRect();
        if (!stage.hasAttribute('data-ambient') || !tint.hasAttribute('data-ready') || bounds.bottom <= 0 || !bounds.width) {
            sendCaptionPalette([]);
            return;
        }
        const scale = captionSample.width / window.innerWidth;
        try {
            captionContext.globalAlpha = 1;
            captionContext.fillStyle = '#0f0f0f';
            captionContext.fillRect(0, 0, captionSample.width, 1);
            captionContext.globalAlpha = .34 * Math.min(1, bounds.bottom / 150);
            captionContext.drawImage(tint, 0, 0, tint.width, tint.height / 3,
                (bounds.left - 100) * scale, 0, (bounds.width + 200) * scale, 1);
            const pixels = captionContext.getImageData(0, 0, captionSample.width, 1).data;
            sendCaptionPalette([0, 6, 12, 18, 24].map(index => Array.from(pixels.slice(index * 4, index * 4 + 3),
                value => value.toString(16).padStart(2, '0')).join('')));
        } catch {
            sendCaptionPalette([]);
        }
    }

    function updateAmbient(force = false) {
        const now = performance.now();
        if (!tintContext || !stage.hasAttribute('data-ambient') || video.readyState < 2 ||
            (!force && (video.seeking || now - paintedAt < 30))) return;
        try {
            tintContext.globalAlpha = force || !tint.hasAttribute('data-ready') ? 1 : .24;
            tintContext.drawImage(video, 0, 0, tint.width, tint.height);
            tint.toggleAttribute('data-ready', true);
            paintedAt = now;
        } catch {
            tint.removeAttribute('data-ready');
        }
        updateCaptionAmbient(force);
    }

    function syncAmbientFrames() {
        const tracking = tintContext && stage.hasAttribute('data-ambient') &&
            !video.paused && !video.ended && !reduceAmbientMotion.matches;
        if (tracking && ambientFrame === null) {
            ambientFrame = requestAmbientFrame(() => {
                ambientFrame = null;
                updateAmbient();
                syncAmbientFrames();
            });
        } else if (!tracking && ambientFrame !== null) {
            cancelAmbientFrame(ambientFrame);
            ambientFrame = null;
        }
    }

    function settingIcon(pathData) {
        const svgNamespace = 'http://www.w3.org/2000/svg';
        const svg = document.createElementNS(svgNamespace, 'svg');
        svg.setAttribute('viewBox', '0 0 24 24');
        svg.setAttribute('fill', 'none');
        svg.setAttribute('stroke', 'currentColor');
        svg.setAttribute('stroke-width', '1.7');
        svg.setAttribute('stroke-linecap', 'round');
        svg.setAttribute('stroke-linejoin', 'round');
        svg.setAttribute('aria-hidden', 'true');
        svg.setAttribute('focusable', 'false');
        const outline = document.createElementNS(svgNamespace, 'path');
        outline.setAttribute('d', pathData);
        svg.append(outline);
        return svg;
    }

    function row(parent, {symbol, text, detail = '', value = '', disabled = false, on, toggle, submenu = false}) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'setting-row';
        button.disabled = disabled;
        const icon = document.createElement('span');
        icon.className = 'setting-glyph';
        if (symbol) icon.append(symbol);
        icon.setAttribute('aria-hidden', 'true');
        const title = document.createElement('span');
        title.textContent = text;
        if (detail) {
            const secondary = document.createElement('span');
            secondary.className = 'setting-detail';
            secondary.textContent = detail;
            title.append(secondary);
        }
        const trailing = document.createElement('span');
        trailing.className = 'setting-value';
        trailing.textContent = value;
        if (submenu) {
            trailing.classList.add('setting-submenu');
            trailing.append(settingIcon('m9 5 7 7-7 7'));
        }
        if (typeof toggle === 'boolean') {
            button.setAttribute('aria-pressed', String(toggle));
            trailing.className = 'setting-switch';
            trailing.setAttribute('aria-hidden', 'true');
        }
        if (on && !disabled) button.addEventListener('click', on);
        button.append(icon, title, trailing);
        parent.append(button);
        return button;
    }

    const speedLabel = value => value === 1 ? 'Normal' : value + '×';
    const sleepLabel = value => settingLabels[value] ?? (value + ' minutes');
    const tracks = () => Array.from(video.audioTracks || []);
    const describeTrack = (track, index) => track.label || track.language || 'Audio track ' + (index + 1);
    const quality = () => video.videoHeight >= 2160 ? '2160p 4K' : video.videoHeight ? video.videoHeight + 'p' : 'Original';
    const panelLabels = {audio:'Audio track', captions:'Subtitles/CC', sleep:'Sleep timer', speed:'Playback speed'};

    function renderSpeed(parent) {
        parent.classList.add('speed-panel');
        const output = document.createElement('output');
        output.className = 'speed-value';
        output.htmlFor = 'settings-speed';
        output.setAttribute('aria-live', 'polite');
        const controls = document.createElement('div');
        controls.className = 'speed-controls';
        const stepButton = (label, path, direction) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'speed-step';
            button.setAttribute('aria-label', label);
            button.append(settingIcon(path));
            button.addEventListener('click', () => setSpeed(video.playbackRate + direction * speedLimits.step));
            return button;
        };
        const decrease = stepButton('Decrease playback speed', 'M5 12h14', -1);
        const increase = stepButton('Increase playback speed', 'M5 12h14M12 5v14', 1);
        const slider = document.createElement('input');
        slider.id = 'settings-speed';
        slider.className = 'speed-slider';
        slider.type = 'range';
        slider.min = String(speedLimits.min);
        slider.max = String(speedLimits.max);
        slider.step = String(speedLimits.step);
        slider.setAttribute('aria-label', 'Playback speed');
        slider.addEventListener('input', () => setSpeed(Number(slider.value)));
        controls.append(decrease, slider, increase);
        const presets = document.createElement('div');
        presets.className = 'speed-presets';
        const presetButtons = speedPresets.map(value => {
            const group = document.createElement('div');
            group.className = 'speed-preset';
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'speed-preset-button';
            button.textContent = Number.isInteger(value) ? value.toFixed(1) : String(value);
            button.setAttribute('aria-label', value + ' times playback speed');
            button.addEventListener('click', () => setSpeed(value));
            group.append(button);
            if (value === 1) {
                const normal = document.createElement('span');
                normal.className = 'speed-preset-label';
                normal.textContent = 'Normal';
                group.append(normal);
            }
            presets.append(group);
            return {button, value};
        });
        function setSpeed(value) {
            video.playbackRate = Math.round(Math.max(speedLimits.min, Math.min(speedLimits.max, value)) * 100) / 100;
            syncSpeedPanel();
        }
        syncSpeedPanel = () => {
            const value = video.playbackRate;
            output.value = value.toFixed(2) + 'x';
            slider.value = String(value);
            slider.setAttribute('aria-valuetext', value.toFixed(2) + ' times normal speed');
            slider.style.setProperty('--speed-progress', Math.max(0, Math.min(100,
                (value - speedLimits.min) / (speedLimits.max - speedLimits.min) * 100)) + '%');
            decrease.disabled = value <= speedLimits.min;
            increase.disabled = value >= speedLimits.max;
            for (const preset of presetButtons) {
                preset.button.setAttribute('aria-pressed', String(Math.abs(value - preset.value) < .001));
            }
        };
        parent.append(output, controls, presets);
        syncSpeedPanel();
    }

    function stopMenuMotion() {
        for (const animation of menuMotion) animation.cancel();
        menuMotion = [];
    }

    function animateMenu(view, start) {
        const {width, height} = getComputedStyle(menu);
        const widthDelta = parseFloat(start.width) - parseFloat(width);
        const heightDelta = parseFloat(start.height) - parseFloat(height);
        const timing = {
            duration: Math.min(320, 165 + Math.hypot(widthDelta, heightDelta) * .52),
            easing: 'cubic-bezier(.25,.75,.3,1)',
            fill: 'backwards',
        };
        // Lay text out at its final width and keep the lower right corner aligned while the frame resizes.
        menuMotion = [
            menu.animate([start, {width, height}], timing),
            view.animate([
                {width, marginLeft: widthDelta + 'px', marginTop: heightDelta + 'px', opacity: 0,
                    transform: panel === 'main' ? 'translateX(-5px)' : 'translateX(5px)'},
                {width, marginLeft: '0px', marginTop: '0px', opacity: 1, transform: 'none'},
            ], timing),
        ];
    }

    function renderMenu(focus = false, focusLabel = '', transition = true) {
        const changingPanel = transition && menu.dataset.panel && menu.dataset.panel !== panel && !reducedMenuMotion.matches;
        let start;
        if (changingPanel) {
            const {width, height} = getComputedStyle(menu);
            start = {width, height};
        }
        stopMenuMotion();
        syncSpeedPanel = null;
        menu.dataset.panel = panel;
        const view = document.createElement('div');
        view.className = 'settings-view';
        const options = document.createElement('div');
        options.className = 'settings-options';
        const focusTargets = new Map();
        const go = next => () => {
            const previous = panel;
            panel = next;
            renderMenu(true, next === 'main' ? panelLabels[previous] : '');
        };
        if (panel === 'main') {
            row(options, {
                symbol: settingIcon('M5 7h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1ZM6 3 5 2m7 1V1m6 2 1-1M6 21l-1 1m7-1v2m6-2 1 1'),
                text:'Ambient mode',toggle:stage.hasAttribute('data-ambient'),
                on: event => {
                    const enabled = stage.toggleAttribute('data-ambient');
                    if (enabled) updateAmbient(true);
                    else updateCaptionAmbient(true);
                    syncAmbientFrames();
                    event.currentTarget.setAttribute('aria-pressed', String(enabled));
                }});
            row(options, {
                symbol: settingIcon('M2 6h8v7l-3 5H4l2-5H2ZM14 6h8v7l-3 5h-3l2-5h-4Z'),
                text:'Annotations',toggle:false,disabled:true});
            const audio = tracks();
            const selected = audio.findIndex(track => track.enabled);
            if (audio.length > 1) focusTargets.set('Audio track', row(options, {
                symbol:settingIcon('M9 18V5l11-2v13M9 8l11-2M9 18c0 1.7-1.8 3-4 3s-3-1-3-2 1.8-3 4-3c1.2 0 2.3.4 3 1m11-1c0 1.7-1.8 3-4 3s-3-1-3-2 1.8-3 4-3c1.2 0 2.3.4 3 1'),
                text:'Audio track',value:selected >= 0 ? describeTrack(audio[selected], selected) : 'Original',
                submenu:true,on:go('audio')}));
            focusTargets.set('Subtitles/CC', row(options, {
                symbol:settingIcon('M3 4h18a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM10 9c-2-2-5-1-5 3s3 5 5 3m9-6c-2-2-5-1-5 3s3 5 5 3'),
                text:'Subtitles/CC',value:settingLabels[captionMode],submenu:true,on:go('captions')}));
            focusTargets.set('Sleep timer', row(options, {
                symbol: settingIcon('M12 2a10 10 0 1 0 10 12A9 9 0 0 1 12 2Zm5 1 2 2m2 3 1 2'),
                text:'Sleep timer',value:sleepLabel(sleep),submenu:true,on:go('sleep')}));
            focusTargets.set('Playback speed', row(options, {
                symbol: settingIcon('M19.5 5.4a10 10 0 1 0 2.4 8M12 12l8-5-6.7 6.3Z'),
                text:'Playback speed',value:speedLabel(video.playbackRate),submenu:true,on:go('speed')}));
            row(options, {
                symbol: settingIcon('M3 7h4m5 0h9M3 17h9m5 0h4M12 7a2.5 2.5 0 1 0-5 0 2.5 2.5 0 0 0 5 0Zm5 10a2.5 2.5 0 1 0-5 0 2.5 2.5 0 0 0 5 0Z'),
                text:'Quality',value:quality(),submenu:true,disabled:true});
        } else {
            const header = document.createElement('div');
            header.className = 'settings-header';
            const back = document.createElement('button');
            back.type = 'button';
            back.className = 'settings-back';
            back.setAttribute('aria-label', 'Back to settings from ' + panelLabels[panel]);
            back.append(settingIcon('m14 6-6 6 6 6'));
            const title = document.createElement('span');
            title.textContent = panelLabels[panel];
            back.append(title);
            back.addEventListener('click', go('main'));
            header.append(back);
            view.append(header);
            const choose = (text, selected, action, detail) => {
                const option = row(options, {
                    symbol: selected ? settingIcon('m5 12 4 4L20 5') : null,
                    text,
                    detail,
                    on: () => {
                        action();
                        const previous = panel;
                        panel = 'main';
                        renderMenu(true, panelLabels[previous]);
                    },
                });
                option.setAttribute('aria-pressed', String(selected));
                return option;
            };
            if (panel === 'speed') renderSpeed(options);
            if (panel === 'captions') {
                for (const value of ['off', 'transcript', 'en', 'vi', 'both']) {
                    const option = row(options, {
                        symbol: captionMode === value ? settingIcon('m5 12 4 4L20 5') : null,
                        text: settingLabels[value],
                        disabled: !haveVietnamese && (value === 'vi' || value === 'both'),
                        on: () => {
                            setCaptions(value);
                            showPanel(false, true);
                        },
                    });
                    option.setAttribute('aria-pressed', String(captionMode === value));
                }
            }
            if (panel === 'sleep') {
                const remaining = Number.isFinite(video.duration)
                    ? Math.ceil(Math.max(0, video.duration - video.currentTime) / 60) + ' min'
                    : '';
                for (const value of ['off', 10, 15, 20, 30, 45, 60, 'end']) {
                    choose(sleepLabel(value), sleep === value, () => setSleep(value), value === 'end' ? remaining : '');
                }
            }
            if (panel === 'audio') tracks().forEach((track, i, all) => choose(describeTrack(track,i), track.enabled,
                () => { all.forEach((item,j) => { item.enabled = j === i; }); }));
        }

        view.append(options);
        menu.setAttribute('aria-label', panelLabels[panel] || 'Player settings');
        menu.replaceChildren(view);
        if (focus) (focusTargets.get(focusLabel) || view.querySelector('button:not(:disabled)'))?.focus({preventScroll:true});
        if (start) animateMenu(view, start);
    }

    function refreshMenu() {
        if (!menu.inert && panel === 'main') {
            const focused = menu.contains(document.activeElement);
            renderMenu(focused);
        }
    }
    function showPanel(open, moveFocus = false) {
        gear.setAttribute('aria-expanded', String(open));
        menu.toggleAttribute('data-open', open);
        menu.inert = !open;
        const tuckPanel = open && expanded();
        lessonPanel.toggleAttribute('data-settings-hidden', tuckPanel);
        lessonPanel.inert = tuckPanel || lessonPanel.hasAttribute('data-panel-closed');
        if (open) {
            panel = 'main';
            renderMenu(moveFocus, '', false);
        } else {
            stopMenuMotion();
            if (moveFocus) gear.focus({preventScroll:true});
        }
        revealControls();
    }
    new ResizeObserver(stopMenuMotion).observe(stage);
    reducedMenuMotion.addEventListener('change', stopMenuMotion);
    gear.addEventListener('click', event => showPanel(menu.inert, event.detail === 0));
    document.addEventListener('click', event => {
        const path = event.composedPath();
        if (!menu.inert && !path.includes(gear) && !path.includes(menu)) showPanel(false);
    });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !menu.inert) {
            event.preventDefault();
            showPanel(false, true);
        }
    });
    document.addEventListener('fullscreenchange', () => showPanel(false));
    for (const event of ['playing', 'pause', 'ended', 'emptied']) video.addEventListener(event, syncAmbientFrames);
    reduceAmbientMotion.addEventListener('change', syncAmbientFrames);
    video.addEventListener('loadeddata', () => updateAmbient(true));
    video.addEventListener('seeked', () => updateAmbient(true));
    video.addEventListener('emptied', () => {
        tint.removeAttribute('data-ready');
        updateCaptionAmbient(true);
    });
    if (captionContext) {
        window.addEventListener('scroll', () => updateCaptionAmbient(true), {passive:true});
        window.addEventListener('resize', () => updateCaptionAmbient(true));
    }
    video.addEventListener('ended', () => { if (sleep === 'end') { setSleep('off'); refreshMenu(); } });
    video.addEventListener('loadedmetadata', refreshMenu);
    video.addEventListener('ratechange', () => {
        if (syncSpeedPanel) syncSpeedPanel();
        else refreshMenu();
    });
    stage.setAttribute('data-ambient', '');
    updateAmbient(true);
    syncAmbientFrames();
}

const fullscreenButton = document.querySelector('#fullscreen');

function expanded() {
    return document.fullscreenElement === viewer || viewer.classList.contains('expanded');
}

function syncSidePanel() {
    const fullscreen = expanded();
    const showChapters = !sideClosed && sideView === 'chapters' && chapters.length > 0;
    const showTranscript = !sideClosed && sideView === 'transcripts' && captionMode === 'transcript';
    const openingTranscript = showTranscript && (container.hidden || lessonPanel.hasAttribute('data-panel-closed'));
    const panelOpen = showChapters || showTranscript;
    const moveFocus = !panelOpen && lessonPanel.contains(document.activeElement);
    lessonPanel.hidden = !fullscreen && !panelOpen;
    lessonPanel.toggleAttribute('data-panel-closed', !panelOpen);
    lessonPanel.inert = !panelOpen || lessonPanel.hasAttribute('data-settings-hidden');
    // Retain the current contents until the fullscreen panel has slid out.
    if (panelOpen || !fullscreen) {
        lessonPanel.toggleAttribute('data-chapters-view', showChapters);
        chapterList.hidden = !showChapters;
        container.hidden = !showTranscript;
        transcriptSearch.hidden = !showTranscript;
        transcriptFooter.hidden = !showTranscript;
    }
    chapterToggle.setAttribute('aria-expanded', String(showChapters));
    chapterTab.setAttribute('aria-pressed', String(showChapters));
    transcriptTab.setAttribute('aria-pressed', String(showTranscript));
    if (moveFocus) (chapterToggle.hidden ? fullscreenButton : chapterToggle).focus({preventScroll:true});
    if (recommendations) {
        const inSidebar = recommendations.parentElement === sidebar;
        const showSidebar = !fullscreen;
        if (showSidebar !== inSidebar) {
            if (recommendations.contains(document.activeElement)) fullscreenButton.focus({preventScroll: true});
            if (showSidebar) sidebar.append(recommendations);
            else watchPage.after(recommendations);
        }
    }
    if (openingTranscript) followTranscriptWord(buttons[active]);
}

chapterTab.hidden = chapterToggle.hidden = !chapters.length;
const chapterButtons = chapters.map(chapter => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'chapter-list-row';
    if (chapter.thumbnail) {
        const image = document.createElement('img');
        image.src = chapter.thumbnail;
        image.alt = '';
        button.append(image);
    }
    const details = document.createElement('span');
    const title = document.createElement('strong');
    title.textContent = chapter.title;
    const time = document.createElement('span');
    time.className = 'chapter-list-time';
    time.textContent = mediaTime(chapter.start_ms / 1000);
    details.append(title, time);
    button.append(details);
    button.addEventListener('click', () => {
        if (player.readyState > 0) seek(chapter.start_ms);
    });
    chapterList.append(button);
    return button;
});
let selectedChapter = -1;
function syncCurrentChapter() {
    const index = chapters.findLastIndex(chapter => chapter.start_ms <= player.currentTime * 1000);
    if (index === selectedChapter) return;
    chapterButtons[selectedChapter]?.removeAttribute('aria-current');
    selectedChapter = index;
    chapterButtons[index]?.setAttribute('aria-current', 'true');
}
function openChapters() {
    sideClosed = false;
    sideView = 'chapters';
    syncSidePanel();
    syncCurrentChapter();
    chapterButtons[selectedChapter]?.scrollIntoView({block:'nearest', inline:'nearest'});
}
if (chapters.length) {
    chapterTab.addEventListener('click', openChapters);
    chapterToggle.addEventListener('click', event => {
        openChapters();
        if (event.detail === 0) chapterTab.focus({preventScroll:true});
    });
    player.addEventListener('timeupdate', syncCurrentChapter);
}
document.querySelector('#lesson-panel-close').addEventListener('click', () => {
    setCaptions('off');
});
if (lessonData.offline) setCaptions('transcript');
else syncSidePanel();

function refreshFullscreenButton() {
    const label = expanded() ? 'Exit full screen' : 'Full screen';
    fullscreenButton.setAttribute('aria-label', label);
    fullscreenButton.setAttribute('aria-pressed', String(expanded()));
    syncSidePanel();
}

function setViewportMode(on) {
    viewer.classList.toggle('expanded', on);
    document.body.classList.toggle('viewer-expanded', on);
    refreshFullscreenButton();
    if (window.parent !== window)
        window.parent.postMessage({type:'listening:video-fullscreen', enabled:on}, location.origin);
}

fullscreenButton.addEventListener('click', async () => {
    if (document.fullscreenElement === viewer) {
        await document.exitFullscreen();
    } else if (expanded()) {
        setViewportMode(false);
    } else {
        if (window.parent !== window && window.parent.speakKingDesktop === true) {
            setViewportMode(true);
            return;
        }
        try {
            await viewer.requestFullscreen();
            refreshFullscreenButton();
        } catch {
            setViewportMode(true);
        }
    }
});

document.addEventListener('fullscreenchange', refreshFullscreenButton);
function toggleTranscript() {
    const showTranscript = captionMode === 'off' || (captionMode === 'transcript' && sideView === 'chapters');
    setCaptions(showTranscript ? 'transcript' : 'off');
}

document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !event.defaultPrevented && viewer.classList.contains('expanded')) setViewportMode(false);
    if (event.code !== 'KeyT' || event.defaultPrevented || event.repeat ||
        event.ctrlKey || event.altKey || event.metaKey || event.shiftKey ||
        event.target?.closest?.('input, textarea, select, [contenteditable], dialog, #settings-menu')) return;
    event.preventDefault();
    toggleTranscript();
});

window.addEventListener('message', (event) => {
    if (window.parent === window || event.source !== window.parent || event.origin !== location.origin) return;
    if (event.data?.type === 'listening:toggle-transcript') toggleTranscript();
    if (event.data?.type === 'listening:seek-percent-key' && seekToPercentKey(event.data.digit)) revealControls();
});

if (window.parent === window && (!recommendations || new URLSearchParams(location.search).has('standalone'))) {
    player.play().catch(() => {});
}
