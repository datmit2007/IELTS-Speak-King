"""Run one offline transcription pass in the ASR runtime."""

import json
from math import isfinite
import os
from pathlib import Path
import sys
from threading import Thread

from app_paths import ASR_MODELS_ROOT, COHERE_MODELS
from tts_worker import watch_parent
from workflow import audio_chunks, progress_line, write_page


def model_role(role):
    return 'full' if role == 'reference' else role


def load_model(role):
    import torch
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
    from transformers.utils.logging import disable_progress_bar

    disable_progress_bar()

    model_name = COHERE_MODELS[model_role(role)]
    weights = ASR_MODELS_ROOT / model_name
    size = (weights / 'model.safetensors').stat().st_size
    cuda = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    if cuda and torch.cuda.mem_get_info()[0] >= size + 768 * 1024**2:
        device, dtype = 'cuda', torch.bfloat16
    else:
        device, dtype = 'cpu', torch.float32
        torch.set_num_threads(min(8, os.cpu_count() or 1))
    print(f'[{model_name}] Loading on {device.upper()}', flush=True)
    processor = AutoProcessor.from_pretrained(weights, local_files_only=True)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(weights, dtype=dtype, local_files_only=True).to(device).eval()
    return processor, model


def recognize(samples, processor, model, timed, language='en', *, keep_text=False):
    import torch

    with torch.inference_mode():
        inputs = processor.apply_transcription_request(samples, language=language).to(model.device, dtype=model.dtype)
        outputs = model.generate(**inputs, return_alignment_logits=timed)
        if not timed:
            return processor.decode(outputs, skip_special_tokens=True,
                                    audio_chunk_index=inputs['audio_chunk_index'])[0].strip()
        transcripts = processor.decode(outputs.sequences, skip_special_tokens=True)
        alignment = processor.align_word_timestamps(
            transcripts, outputs.alignment_logits, inputs['attention_mask'],
            language=language, audio_chunk_index=inputs['audio_chunk_index'])
    return alignment[0] if keep_text else alignment[0]['chunks']


def timed_words(chunks, start, end):
    previous_end = start
    for chunk in chunks:
        text = chunk['text'].strip()
        onset, finish = chunk['timestamp']
        if not text or not all(t is not None and isfinite(t) for t in (onset, finish)):
            continue
        onset = max(previous_end, start + round(onset * 1000))
        finish = min(end, max(onset + 1, start + round(finish * 1000)))
        if onset < finish:
            yield dict(text=text, start_ms=onset, end_ms=finish)
            previous_end = finish


def transcribe_text(role, wave, output, processor, model, language, speaker_count=None):
    from speakers import Paragraphs, speaker_turns

    root = ASR_MODELS_ROOT / 'Pyannote'
    turns = []
    if speaker_count != 0 and (root / 'model.onnx').is_file() and (root / 'titanet.onnx').is_file():
        try:
            print('Detecting speaker changes', flush=True)
            turns = speaker_turns(wave, root, speaker_count)
            detected = len({speaker for _, _, speaker in turns})
            print(f'Speaker detection: {detected} distinct labels', flush=True)
        except Exception as error:
            print(f'Speaker detection unavailable: {error}. Using ordinary paragraphs.', flush=True)
    paragraphs = Paragraphs(turns)
    print(f'\nModel: {role} transcribing', flush=True)
    for start, end, duration, samples in audio_chunks(wave):
        if float(abs(samples).max()) > 1e-5:
            result = recognize(samples, processor, model, True, None if language == 'auto' else language,
                               keep_text=True)
            paragraphs.add(result['text'], timed_words(result['chunks'], start, end), start_ms=start)
        progress_line('[3/4] Transcribing', end / 1000, duration / 1000)
    print(flush=True)
    if not paragraphs.blocks:
        raise ValueError('No speech was detected in this file.')
    write_page(output, paragraphs.render())


def transcribe(role, wave, output, processor, model, language):
    primary = role != 'reference'
    model_id = COHERE_MODELS[model_role(role)].lower()
    state = dict(model=model_id, language=language, status='running', segments=[])
    if not primary and output.is_file():
        saved = json.loads(output.read_text(encoding='utf-8'))
        if saved['model'] != model_id:
            raise ValueError('The saved reference uses a different model.')
        if saved.get('language', 'en') == language:
            state['segments'] = saved['segments']
    segments = state['segments']
    words = []
    processed = 0
    saved_count = len(segments)
    print(f'\nModel: {role} transcribing', flush=True)
    for i, (start, end, duration, samples) in enumerate(audio_chunks(wave)):
        state['duration_ms'] = duration
        if i < saved_count:
            saved = segments[i]
            if (saved['start_ms'], saved['end_ms']) != (start, end):
                raise ValueError('Saved reference segments do not match the audio.')
        else:
            result = ([] if primary else '')
            if float(abs(samples).max()) > 1e-5:
                result = recognize(samples, processor, model, primary, None if language == 'auto' else language)
            if primary:
                words.extend(timed_words(result, start, end))
            else:
                segments.append(dict(start_ms=start, end_ms=end, text=result))
                write_page(output, json.dumps(state, ensure_ascii=False, indent=2))
        processed = i + 1
        label = '[3/4] Transcribing' if primary else '[Reference] Transcribing'
        progress_line(label, end / 1000, duration / 1000)
    if processed < saved_count:
        raise ValueError('Saved reference segments extend past the audio.')
    print(flush=True)
    if primary:
        state = dict(duration_ms=state['duration_ms'], words=words)
    else:
        state['status'] = 'complete'
    write_page(output, json.dumps(state, ensure_ascii=False, indent=2))


def main(role, parent_pid):
    Thread(target=watch_parent, args=(parent_pid,), daemon=True).start()
    processor, model = load_model(role)
    print(f'\nModel: {role} ready', flush=True)
    line = sys.stdin.readline()
    if line:
        wave, output, language, text_only, *options = json.loads(line)
        if text_only:
            transcribe_text(role, Path(wave), Path(output), processor, model, language, *options)
        else:
            transcribe(role, Path(wave), Path(output), processor, model, language)


if __name__ == '__main__':
    role = sys.argv[1]
    try:
        main(role, int(sys.argv[2]))
    except Exception as error:
        detail = ' '.join(str(error).split())
        print(f'\nModel: {role} error {detail}', flush=True)
        raise
