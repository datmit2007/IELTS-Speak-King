"""Higgs offline voice cloning through the audio.cpp C ABI on Apple silicon."""
import atexit
from array import array
from contextlib import ExitStack
import ctypes as ffi
from math import isfinite
import os
from pathlib import Path
from struct import iter_unpack
from tempfile import TemporaryDirectory
import wave

from higgs_tts import prepare_reference
from resources import HIGGS_METAL_LIBRARY


class ModelConfig(ffi.Structure):
    _fields_ = [(key, ffi.c_char_p) for key in ('family', 'config', 'weights', 'spec')]


class BackendConfig(ffi.Structure):
    _fields_ = [('backend', ffi.c_char_p), ('device', ffi.c_int), ('threads', ffi.c_int)]


def read_reference(voice, scratch):
    path, transcript = prepare_reference(voice, scratch)
    with wave.open(os.fsdecode(path), 'rb') as source:
        frames = source.getnframes()
        rate = source.getframerate()
        channels = source.getnchannels()
        width = source.getsampwidth()
        data = source.readframes(frames)
    if len(data) != frames * channels * width:
        raise ValueError('The WAV reference is incomplete.')
    if width == 1:
        samples = array('f', ((sample - 128) / 128 for sample in data))
    elif width == 3:
        samples = array('f', (int.from_bytes(data[pos:pos + 3], 'little', signed=True) / 8388608
                              for pos in range(0, len(data), 3)))
    else:
        encoding, scale = {2: ('<h', 32768), 4: ('<i', 2147483648)}[width]
        samples = array('f', (value / scale for value, in iter_unpack(encoding, data)))
    return samples, frames, rate, channels, transcript


def load_metal(runtime, weights, reference_conditioning):
    engine = ffi.CDLL(str(runtime / HIGGS_METAL_LIBRARY))
    handle, string, integer = ffi.c_void_p, ffi.c_char_p, ffi.c_int
    out = ffi.POINTER(handle)
    floats = ffi.POINTER(ffi.c_float)
    for name, result, parameters in (
        ('last_error', string, []),
        ('registry_create', integer, [string, out]),
        ('registry_free', None, [handle]),
        ('model_load', integer, [handle, string, ffi.POINTER(ModelConfig), handle, out]),
        ('model_free', None, [handle]),
        ('session_create', integer, [handle, string, string, ffi.POINTER(BackendConfig), handle, out]),
        ('session_free', None, [handle]),
        ('request_create', handle, []),
        ('request_free', None, [handle]),
        ('request_set_text', integer, [handle, string, string]),
        ('request_set_voice_audio', integer, [handle, floats, ffi.c_size_t, integer, integer]),
        ('request_set_option', integer, [handle, string, string]),
        ('session_run', integer, [handle, handle, out]),
        ('result_audio', integer, [handle, ffi.POINTER(floats), ffi.POINTER(ffi.c_size_t),
                                  ffi.POINTER(integer), ffi.POINTER(integer)]),
        ('result_free', None, [handle]),
    ):
        function = getattr(engine, 'audiocpp_' + name)
        function.restype = result
        function.argtypes = parameters

    def check(status):
        if status:
            detail = engine.audiocpp_last_error() or b'Audio engine error.'
            raise RuntimeError('Higgs Metal: ' + detail.decode('utf-8', errors='replace'))

    registry, model, session = handle(), handle(), handle()
    with ExitStack() as resources:
        check(engine.audiocpp_registry_create(None, ffi.byref(registry)))
        resources.callback(engine.audiocpp_registry_free, registry)
        config = ModelConfig(b'higgs_audio_tts', None, None, None)
        check(engine.audiocpp_model_load(registry, os.fsencode(weights), ffi.byref(config), None, ffi.byref(model)))
        resources.callback(engine.audiocpp_model_free, model)
        metal = BackendConfig(b'metal', 0, min(8, os.cpu_count() or 1))
        check(engine.audiocpp_session_create(model, b'clon', b'offline', ffi.byref(metal), None, ffi.byref(session)))
        resources.callback(engine.audiocpp_session_free, session)
        scratch = Path(resources.enter_context(TemporaryDirectory(prefix='speak-king-higgs-')))
        reference = reference_conditioning(lambda voice: read_reference(voice, scratch))
        atexit.register(resources.pop_all().close)

    def generate(text):
        samples, frames, rate, channels, transcript = reference()
        pcm = (ffi.c_float * len(samples)).from_buffer(samples)
        request = engine.audiocpp_request_create()
        if not request:
            raise RuntimeError('Could not create a Higgs request.')
        result = handle()
        try:
            check(engine.audiocpp_request_set_text(request, text.encode(), None))
            check(engine.audiocpp_request_set_voice_audio(request, pcm, frames, rate, channels))
            for key, value in ((b'reference_text', transcript), (b'max_tokens', b'1024'), (b'text_chunk_size', b'280')):
                check(engine.audiocpp_request_set_option(request, key, value))
            check(engine.audiocpp_session_run(session, request, ffi.byref(result)))
            audio, length, sample_rate, channel_count = floats(), ffi.c_size_t(), integer(), integer()
            check(engine.audiocpp_result_audio(result, ffi.byref(audio), ffi.byref(length),
                                              ffi.byref(sample_rate), ffi.byref(channel_count)))
            if not audio or not length.value or sample_rate.value <= 0 or channel_count.value != 1:
                raise RuntimeError('Higgs returned invalid audio.')
            output = array('h')
            for sample in audio[:length.value]:
                if not isfinite(sample):
                    raise RuntimeError('Higgs returned invalid samples.')
                output.append(max(-32768, min(32767, round(sample * 32768))))
            return output, sample_rate.value
        finally:
            if result:
                engine.audiocpp_result_free(result)
            engine.audiocpp_request_free(request)

    return generate
