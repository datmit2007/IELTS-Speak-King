"""Run Higgs from the app's resource pack."""
import atexit
from array import array
import ctypes as ffi
from math import isfinite
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import wave

from app_paths import MACOS, app_home
from resources import COMPONENTS, installed_component


class AudioResult(ffi.Structure):
    _fields_ = [('sample_rate', ffi.c_int32), ('channels', ffi.c_int32),
                ('sample_count', ffi.c_size_t), ('samples', ffi.POINTER(ffi.c_float)),
                ('error', ffi.c_char_p)]


CHATGPT_FIRST_SENTENCE = ('Hey, so I’ve been thinking about how much easier it is to learn something '
                          'when you actually enjoy the process.')


def prepare_reference(voice, scratch):
    audio = voice['audio']
    transcript = voice['transcript'].strip()
    if not transcript:
        raise ValueError('Higgs needs the words spoken in the reference recording.')
    if voice['id'] == 'chatgpt' and transcript.startswith(CHATGPT_FIRST_SENTENCE + ' '):
        # The built-in recording is 39 seconds. Its first sentence ends before 5.55 seconds.
        with wave.open(str(audio), 'rb') as source:
            frames = round(source.getframerate() * 5.55)
            if source.getnframes() > frames:
                audio = scratch / 'chatgpt.wav'
                with wave.open(str(audio), 'wb') as destination:
                    destination.setparams(source.getparams())
                    destination.writeframes(source.readframes(frames))
                transcript = CHATGPT_FIRST_SENTENCE
    return os.fsencode(audio), transcript.encode()


def load_higgs(reference_conditioning):
    home = app_home()
    if not all(installed_component(home, part) for part in ('higgs', 'higgs-runtime')):
        raise RuntimeError('Install Higgs from Resource packs before loading it.')

    runtime = home / COMPONENTS['higgs-runtime'][0]
    model = home / COMPONENTS['higgs'][0] / 'q4_k_m.gguf'
    if MACOS:
        from higgs_metal import load_metal

        return load_metal(runtime, model, reference_conditioning)
    handle_type, string = ffi.c_void_p, ffi.c_char_p
    result_type = ffi.POINTER(AudioResult)
    directory = os.add_dll_directory(str(runtime))
    try:
        engine = ffi.CDLL(str(runtime / 'audiocpp_engine.dll'))
        engine.audiocpp_create.argtypes = []
        engine.audiocpp_create.restype = handle_type
        engine.audiocpp_destroy.argtypes = [handle_type]
        engine.audiocpp_destroy.restype = None
        engine.audiocpp_load_model.argtypes = [handle_type, string, ffi.c_int, ffi.c_int32, ffi.c_int32, string, string]
        engine.audiocpp_load_model.restype = ffi.c_int
        engine.audiocpp_last_error.argtypes = [handle_type]
        engine.audiocpp_last_error.restype = string
        engine.audiocpp_generate_voice_clone.argtypes = [handle_type, string, string, string, string,
                                                         handle_type, handle_type, result_type]
        engine.audiocpp_generate_voice_clone.restype = ffi.c_int
        engine.audiocpp_free_result.argtypes = [result_type]
        engine.audiocpp_free_result.restype = None
        handle = engine.audiocpp_create()
        if not handle:
            raise RuntimeError('Could not start the Higgs engine.')
    except BaseException:
        directory.close()
        raise

    def close():
        engine.audiocpp_destroy(handle)
        directory.close()

    try:
        # The Studio ABI uses backend 2 for CUDA. The Q4 file stores its native quantization.
        if engine.audiocpp_load_model(handle, os.fsencode(model), 2, 0, 8, b'native', b'{}'):
            detail = engine.audiocpp_last_error(handle) or b'CUDA model loading failed.'
            raise RuntimeError('Higgs could not load: ' + detail.decode('utf-8', errors='replace'))
    except BaseException:
        close()
        raise
    atexit.register(close)
    scratch = TemporaryDirectory(prefix='speak-king-higgs-')
    atexit.register(scratch.cleanup)
    reference = reference_conditioning(lambda voice: prepare_reference(voice, Path(scratch.name)))

    def generate(text):
        audio, transcript = reference()
        result = AudioResult()
        try:
            options = b'{"max_tokens":1024,"text_chunk_size":280}'
            status = engine.audiocpp_generate_voice_clone(handle, text.encode(), audio, transcript, options,
                                                          None, None, ffi.byref(result))
            if status:
                detail = result.error or b'Audio generation failed.'
                if b'alloc' in detail.lower() or b'out of memory' in detail.lower():
                    raise RuntimeError('Higgs ran out of GPU memory. Try a shorter WAV reference with its transcript.')
                raise RuntimeError('Higgs could not generate audio: ' + detail.decode('utf-8', errors='replace'))
            if not result.samples or not result.sample_count or result.channels != 1 or result.sample_rate <= 0:
                raise RuntimeError('Higgs returned invalid audio.')
            samples = array('h')
            for sample in result.samples[:result.sample_count]:
                if not isfinite(sample):
                    raise RuntimeError('Higgs returned invalid samples.')
                samples.append(max(-32768, min(32767, round(sample * 32768))))
            return samples, result.sample_rate
        finally:
            engine.audiocpp_free_result(ffi.byref(result))

    return generate
