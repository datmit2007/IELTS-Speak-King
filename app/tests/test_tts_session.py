"""Exercise resident-worker lifecycle with a tiny real subprocess, without a model/GPU."""
import io
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tts_library
import tts_session
import tts_worker


@unittest.skipUnless('higgs' in tts_library.MODELS, 'Higgs runs on Windows')
class HiggsRequestTests(unittest.TestCase):
    def test_higgs_uses_reference_and_requires_its_transcript(self):
        reference = {'id': 'chatgpt', 'transcript': 'Hello.'}
        with patch.object(tts_library, 'read_reference_voice', return_value=reference) as read_voice:
            result = tts_library.validate_request({'model': 'higgs', 'text': 'Good morning.'})
            self.assertEqual(result, dict(model='higgs', texts=['Good morning.'], reference_voice='chatgpt'))
            read_voice.assert_called_once_with('chatgpt')
            reference['transcript'] = ' '
            with self.assertRaisesRegex(ValueError, 'words spoken'):
                tts_library.validate_request({'model': 'higgs', 'text': 'Hello.'})


FAKE_WORKER = r'''
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import uuid
import wave

model, trace_path, project_path = sys.argv[1:]
pid = os.getpid()
trace_path, projects = Path(trace_path), Path(project_path)

def trace(action):
    with trace_path.open('a', encoding='utf-8') as out:
        out.write(json.dumps({'action':action, 'pid':pid, 'model':model}) + '\n')

def emit(event, **values):
    print('__TTS_SESSION__' + json.dumps(dict(event=event, **values)), flush=True)

trace('start')
emit('started', pid=pid)
emit('ready', pid=pid)
for line in sys.stdin:
    command = json.loads(line)
    if command['action'] == 'unload':
        trace('exit')
        break
    request = json.loads(Path(command['request']).read_text(encoding='utf-8'))
    if request['texts'] == ['__CRASH__']:
        trace('crash')
        os._exit(7)
    for text in request['texts']:
        now = datetime.now(timezone(timedelta(hours=7)))
        day = now.strftime('%Y-%m-%d')
        identity = uuid.uuid4().hex
        folder = projects / day
        folder.mkdir(parents=True, exist_ok=True)
        audio_path = folder / (identity + '.wav')
        with wave.open(str(audio_path), 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(24000)
            audio.writeframes(b'\x01\x00' * 2400)
        entry = dict(schema='english-listening/tts/1', id=identity, date=day,
                     created_at=now.isoformat(), text=text, model=model, model_name=model,
                     media=audio_path.name, duration_ms=100, sample_rate=24000)
        if request.get('voice_design'):
            entry['voice_design'] = request['voice_design']
        metadata = audio_path.with_suffix('.json')
        metadata.write_text(json.dumps(entry), encoding='utf-8')
        emit('audio', path=str(metadata))
    trace('batch')
    emit('complete', count=len(request['texts']))
'''


class TTSSessionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.worker = self.root / 'fake_tts.py'
        self.worker.write_text(FAKE_WORKER, encoding='utf-8')
        self.trace = self.root / 'lifecycle.jsonl'
        self.projects = self.root / 'app' / 'Projects' / 'tts'
        self.state = self.root / 'app' / '.state'
        self.state.mkdir(parents=True)
        self.lines = []
        self.patch = patch.object(tts_session, 'TTS_ROOT', self.root)
        self.patch.start()
        command = lambda model: [sys.executable, '-B', '-u', str(self.worker), model,
                                 str(self.trace), str(self.projects)]
        self.session = tts_session.TTSSession(self.state)
        self.session._command = command

    def tearDown(self):
        try:
            self.session.unload()
        finally:
            self.patch.stop()
            self.temporary.cleanup()

    def request(self, name, model='chatterbox', texts=None, voice_design=None):
        path = self.state / name / 'request.json'
        payload = {'model':model, 'texts':texts or ['A sentence to speak.']}
        if voice_design:
            payload['voice_design'] = voice_design
        tts_library.write_json(path, payload)
        return path

    def events(self):
        return [json.loads(line) for line in self.trace.read_text(encoding='utf-8').splitlines()]

    def test_two_batches_reuse_loaded_worker_and_preserve_every_sentence(self):
        self.session.load('chatterbox', on_line=self.lines.append)
        resident = self.session.snapshot()
        self.assertEqual(resident['status'], 'ready')
        self.assertIsInstance(resident['pid'], int)
        first = self.request('one', texts=['First sentence.', 'Second sentence.'])
        self.session.generate(first, on_line=self.lines.append)
        self.session.generate(self.request('two', texts=['Third sentence.']), on_line=self.lines.append)
        self.assertEqual(self.session.snapshot()['pid'], resident['pid'])
        self.assertEqual(self.session.snapshot()['status'], 'ready')
        self.assertEqual([event['action'] for event in self.events()], ['start', 'batch', 'batch'])
        entries = [json.loads(path.read_text(encoding='utf-8')) for path in self.projects.glob('*/*.json')]
        self.assertCountEqual([entry['text'] for entry in entries], ['First sentence.', 'Second sentence.', 'Third sentence.'])
        self.assertEqual(sum(line.startswith('Audio: ') for line in self.lines), 3)
        self.assertTrue(all(path.with_suffix('.wav').is_file() for path in self.projects.glob('*/*.json')))

    def test_switch_exits_previous_worker_before_starting_the_next(self):
        self.session.load('chatterbox')
        first_pid = self.session.snapshot()['pid']
        self.session.load('qwen3')
        snapshot = self.session.snapshot()
        self.assertEqual(snapshot['model'], 'qwen3')
        self.assertEqual(snapshot['status'], 'ready')
        events = self.events()
        self.assertEqual([event['action'] for event in events], ['start', 'exit', 'start'])
        self.assertEqual(events[1]['pid'], first_pid)
        self.assertEqual(events[2]['pid'], snapshot['pid'])

    def test_explicit_unload_is_idempotent_and_next_generate_loads_again(self):
        self.session.generate(self.request('first'))
        self.session.unload()
        self.assertEqual(self.session.snapshot()['status'], 'unloaded')
        self.assertIsNone(self.session.snapshot()['pid'])
        self.session.unload()
        self.assertEqual([event['action'] for event in self.events()], ['start', 'batch', 'exit'])
        self.session.generate(self.request('second'))
        self.assertEqual(self.session.snapshot()['status'], 'ready')
        self.assertEqual(sum(event['action'] == 'start' for event in self.events()), 2)

    def test_crashed_worker_is_not_reported_as_resident_and_can_be_retried(self):
        with self.assertRaises(RuntimeError):
            self.session.generate(self.request('crash', texts=['__CRASH__']))
        snapshot = self.session.snapshot()
        self.assertIn(snapshot['status'], ('error', 'unloaded'))
        self.assertIsNone(snapshot['pid'])
        self.session.generate(self.request('retry', texts=['This retry works.']))
        self.assertEqual(self.session.snapshot()['status'], 'ready')
        self.assertEqual([event['action'] for event in self.events()], ['start', 'crash', 'start', 'batch'])

    def test_idle_worker_death_is_reflected_in_live_status(self):
        self.session.load('chatterbox')
        pid = self.session.snapshot()['pid']
        self.assertEqual(self.events()[0]['pid'], pid)
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and self.session.snapshot()['status'] == 'ready':
            time.sleep(0.02)
        snapshot = self.session.snapshot()
        self.assertIn(snapshot['status'], ('error', 'unloaded'))
        self.assertIsNone(snapshot['pid'])

    def test_voice_design_changes_between_batches_without_reloading(self):
        settings = [dict(preset='Natural', instruction=tts_library.VOICE_PRESETS['Natural']),
                    dict(preset='Custom', instruction='A calm female voice. Speak clearly.')]
        for index, voice in enumerate(settings):
            request = self.request(str(index), model='qwen3_design', texts=['Sentence ' + str(index)], voice_design=voice)
            self.session.generate(request, on_line=self.lines.append)
        self.assertEqual([event['action'] for event in self.events()], ['start', 'batch', 'batch'])
        saved = sorted((json.loads(path.read_text(encoding='utf-8')) for path in self.projects.glob('*/*.json')),
                       key=lambda entry: entry['text'])
        self.assertEqual([entry['voice_design'] for entry in saved], settings)

    def test_reference_conditioning_reuses_model_and_prepares_new_voice_when_selection_changes(self):
        import shadowing

        first = dict(id='chatgpt', name='ChatGPT')
        second = dict(id='abc', name='Practice voice')
        with patch.object(shadowing, 'selected_reference_id', side_effect=['chatgpt', 'chatgpt', 'abc']), \
             patch.object(shadowing, 'read_reference_voice', side_effect=[first, second]) as read:
            prepared = []
            conditioning = shadowing.reference_conditioning(lambda voice: prepared.append(voice) or voice['name'])
            self.assertEqual([conditioning(), conditioning(), conditioning()], ['ChatGPT', 'ChatGPT', 'Practice voice'])
        self.assertEqual(prepared, [first, second])
        self.assertEqual([call.args[0] for call in read.call_args_list], ['chatgpt', 'abc'])

    def test_original_worker_bridge_applies_each_preset_and_saves_matching_metadata(self):
        settings = [dict(preset='Natural', instruction=tts_library.VOICE_PRESETS['Natural']),
                    dict(preset='Custom', instruction='A relaxed female voice with a British accent.')]
        requests = [self.request('bridge-' + str(index), model='qwen3_design',
                                 texts=['Spoken sentence ' + str(index)], voice_design=voice)
                    for index, voice in enumerate(settings)]
        commands = [dict(action='generate', request=str(path)) for path in requests]
        commands.append(dict(action='unload'))
        stream = io.StringIO(''.join(json.dumps(command) + '\n' for command in commands))
        generated, events = [], []
        loads = []

        def save_audio(folder, label, samples, rate):
            target = folder / 'generated.wav'
            with wave.open(str(target), 'wb') as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(rate)
                audio.writeframes(bytes([1, 0]) * 2400)
            return target

        def run_worker(key, output_root):
            loads.append(key)
            voice = module.load_voice_design_settings()
            while True:
                text = input('VoiceDesign > ')
                if text == '/exit':
                    return 0
                if text == '/config':
                    voice = module.select_voice_design_settings(voice)
                    continue
                generated.append((text, dict(voice)))
                module.save_audio(output_root, 'VoiceDesign', None, 24000)

        module = SimpleNamespace(run_worker=run_worker, save_audio=save_audio)
        with patch.object(tts_worker, 'load_shadowing', return_value=module), \
             patch.object(tts_library, 'default_voice_design', return_value=settings[0]), \
             patch.object(sys, 'stdin', stream), \
             patch.object(tts_worker, 'emit', side_effect=lambda event, **values: events.append(dict(event=event, **values))):
            self.assertEqual(tts_worker.run_session('qwen3_design', self.projects), 0)
        self.assertEqual(loads, ['qwen3_design'])
        self.assertEqual(generated, [('Spoken sentence 0', settings[0]), ('Spoken sentence 1', settings[1])])
        self.assertEqual([event['event'] for event in events], ['ready', 'audio', 'complete', 'audio', 'complete'])
        saved = [tts_library.read_entry(Path(event['path'])) for event in events if event['event'] == 'audio']
        self.assertEqual([entry['voice_design'] for entry in saved], settings)
        self.assertEqual([entry['text'] for entry in saved], ['Spoken sentence 0', 'Spoken sentence 1'])
        self.assertTrue(all(not (path.parent / 'generated').exists() for path in requests))


if __name__ == '__main__':
    unittest.main()
