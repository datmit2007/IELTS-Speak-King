(() => {
    const descriptions = {
        nano:'Faster transcription',
        full:'Higher accuracy',
        both:'Watch after Nano finishes. Compare both transcripts later.',
        chatterbox:'Reference voice',
        qwen3:'Reference voice or VoiceDesign',
        higgs:'Reference voice with a transcript',
        clone:'Match the saved voice recording',
        design:'Use your saved voice description',
        Natural:'Warm, relaxed American male voice',
        'Slow shadowing':'Slow and clear, with natural phrasing',
        'Young American female':'Bright, casual and friendly',
        Custom:'Write your own voice description',
    };
    let opened = null;
    function span(className, text) {
        const element = document.createElement('span');
        element.className = className;
        if (text !== undefined) element.textContent = text;
        return element;
    }
    for (const select of document.querySelectorAll('[data-option-picker]')) {
        const trigger = document.createElement('button');
        trigger.id = select.id + '-trigger';
        trigger.type = 'button';
        trigger.className = 'option-trigger';
        trigger.setAttribute('aria-haspopup', 'listbox');
        trigger.setAttribute('aria-expanded', 'false');
        const value = span('option-current');
        value.id = select.id + '-value';
        trigger.setAttribute('aria-labelledby', select.getAttribute('aria-labelledby') + ' ' + value.id);
        const arrow = span('option-chevron');
        arrow.setAttribute('aria-hidden', 'true');
        trigger.append(value, arrow);
        const menu = document.createElement('div');
        menu.id = select.id + '-options';
        menu.className = 'option-menu';
        menu.setAttribute('role', 'listbox');
        menu.setAttribute('aria-labelledby', select.getAttribute('aria-labelledby'));
        menu.setAttribute('popover', 'manual');
        menu.hidden = true;
        trigger.setAttribute('aria-controls', menu.id);
        select.after(trigger, menu);
        select.setAttribute('aria-hidden', 'true');
        select.tabIndex = -1;
        let signature = '';
        const picker = {button:trigger, refresh, close, position};
        select.optionPicker = picker;
        function close(returnFocus = false) {
            if (opened !== picker) return;
            opened = null;
            trigger.setAttribute('aria-expanded', 'false');
            if (menu.hidePopover && menu.matches(':popover-open')) menu.hidePopover();
            menu.hidden = true;
            if (returnFocus) trigger.focus({preventScroll:true});
        }
        function position() {
            if (opened !== picker) return;
            const rect = trigger.getBoundingClientRect();
            if (!rect.width || !rect.height) return close();
            const width = Math.min(rect.width, window.innerWidth - 24);
            menu.style.width = width + 'px';
            const below = window.innerHeight - rect.bottom - 20;
            const above = rect.top - 20;
            const wanted = Math.min(menu.scrollHeight + 2, 300);
            const down = below >= wanted || below >= above;
            const height = Math.max(48, Math.min(wanted, down ? below : above));
            menu.style.maxHeight = height + 'px';
            menu.style.left = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)) + 'px';
            menu.style.top = (down ? rect.bottom + 8 : rect.top - height - 8) + 'px';
        }
        function open() {
            if (trigger.disabled) return;
            if (opened === picker) return close(true);
            opened?.close();
            refresh();
            opened = picker;
            menu.hidden = false;
            if (menu.showPopover) menu.showPopover();
            trigger.setAttribute('aria-expanded', 'true');
            position();
            (menu.querySelector('[aria-selected="true"]:not(:disabled)') || menu.querySelector('button:not(:disabled)'))?.focus();
        }
        function choose(option) {
            if (option.disabled || select.disabled) return;
            close(true);
            select.value = option.value;
            select.dispatchEvent(new Event('input', {bubbles:true}));
            select.dispatchEvent(new Event('change', {bubbles:true}));
            refresh();
        }
        function refresh() {
            if (opened === picker && !trigger.getClientRects().length) close();
            trigger.disabled = select.disabled || ![...select.options].some(option => !option.disabled);
            const selected = select.selectedOptions[0];
            value.textContent = selected?.textContent || select.dataset.emptyLabel || 'Choose an option';
            const options = [...select.options].filter(option => !option.hidden);
            const next = JSON.stringify([select.value, ...options.map(option => [option.value, option.textContent, option.disabled])]);
            if (next === signature) {
                if (opened === picker) position();
                return;
            }
            signature = next;
            const hadFocus = menu.contains(document.activeElement);
            menu.replaceChildren();
            for (const option of options) {
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'option-row';
                button.setAttribute('role', 'option');
                button.setAttribute('aria-selected', String(option.value === select.value));
                button.setAttribute('aria-label', option.textContent);
                button.tabIndex = -1;
                button.disabled = option.disabled;
                const copy = span('option-copy');
                copy.append(span('option-name', option.textContent));
                const description = option.disabled ? 'Unavailable on this computer' : descriptions[option.value];
                if (description && select.dataset.optionPicker !== 'reference') copy.append(span('option-description', description));
                button.append(copy);
                button.addEventListener('click', () => choose(option));
                menu.append(button);
            }
            if (opened === picker) {
                position();
                if (hadFocus) menu.querySelector('[aria-selected="true"]:not(:disabled)')?.focus({preventScroll:true});
            }
        }
        trigger.addEventListener('click', open);
        trigger.addEventListener('keydown', event => {
            if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
                event.preventDefault();
                if (opened !== picker) open();
            }
        });
        menu.addEventListener('keydown', event => {
            const options = [...menu.querySelectorAll('button:not(:disabled)')];
            const current = options.indexOf(document.activeElement);
            let index;
            if (event.key === 'ArrowDown') index = (current + 1) % options.length;
            else if (event.key === 'ArrowUp') index = (current - 1 + options.length) % options.length;
            else if (event.key === 'Home') index = 0;
            else if (event.key === 'End') index = options.length - 1;
            else if (event.key === 'Tab') {
                close(true); // Native Tab navigation continues from the field trigger.
                return;
            } else if (event.key.length === 1 && event.key !== ' ') {
                index = options.findIndex(option => option.getAttribute('aria-label').toLowerCase().startsWith(event.key.toLowerCase()));
            }
            if (index !== undefined && index >= 0) {
                event.preventDefault();
                options[index]?.focus();
            }
        });
        select.addEventListener('change', refresh);
        refresh();
    }
    document.addEventListener('click', event => {
        if (!opened) return;
        const menu = document.getElementById(opened.button.getAttribute('aria-controls'));
        if (opened.button.contains(event.target)) return;
        const box = menu.getBoundingClientRect();
        const onBackdrop = event.target === menu &&
            (event.clientX < box.left || event.clientX >= box.right || event.clientY < box.top || event.clientY >= box.bottom);
        if (onBackdrop || !menu.contains(event.target)) {
            event.preventDefault();
            event.stopPropagation();
            opened.close(true);
        }
    }, true);
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && opened) {
            event.preventDefault();
            event.stopPropagation();
            opened.close(true);
        }
    }, true);
    document.querySelector('#create-dialog')?.addEventListener('close', () => opened?.close());
    document.querySelector('.create-tabs')?.addEventListener('click', () => opened?.close());
    window.addEventListener('resize', () => opened?.position());
    window.addEventListener('scroll', () => opened?.position(), true);
})();
