from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
from struct import pack
import sys
import tempfile
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import resources
import workflow


def component_files(part):
    _, paths, snapshot = resources.COMPONENTS[part]
    if not snapshot:
        return {path: b'fixture' for path in paths}
    revision = 'a' * 40
    return {'refs/main': revision.encode(), **{f'snapshots/{revision}/{path}': b'fixture' for path in paths}}


def archive(files):
    result = BytesIO()
    with ZipFile(result, 'w') as package:
        for path, content in files.items():
            package.writestr(path, content)
    return result.getvalue()


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='.pack-test-', dir=Path(__file__).resolve().parents[2])
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.index = self.home / 'downloads.json'
        self.downloads = resources.ResourceDownloads(self.home, self.index)

    def test_metal_higgs_upgrade_keeps_tensor_payload_and_restores_singleton_dimensions(self):
        from higgs_gguf import upgrade_studio_checkpoint

        def field(value):
            return pack('<Q', len(value)) + value

        metadata = b''.join((
            field(b'general.architecture') + pack('<I', 8) + field(b'higgs_tts'),
            field(b'general.name') + pack('<I', 8) + field(b'higgs_audio_v3_tts_4b'),
            field(b'audiocpp.tensor_container') + pack('<I', 8) + field(b'gguf'),
            field(b'audiocpp.format_version') + pack('<II', 4, 1),
            field(b'audiocpp.tensor_names') + pack('<IIQ', 9, 8, 1) + field(b'test'),
            field(b'audiocpp.tensor_ranks') + pack('<IIQi', 9, 5, 1, 3),
        ))
        descriptor = field(b'test') + pack('<IQQIQ', 2, 1, 512, 0, 0)
        header = b'GGUF' + pack('<IQQ', 3, 1, 6) + metadata + descriptor
        weights = b'\x12\x34\x56\x78' * 512
        checkpoint = self.home / 'q4_k_m.gguf'
        checkpoint.write_bytes(header + bytes(-len(header) % 32) + weights)

        upgrade_studio_checkpoint(checkpoint)

        shapes = field(b'audiocpp.tensor_shapes') + pack('<IIQqqq', 9, 11, 3, 1, 512, 1)
        expected_header = b'GGUF' + pack('<IQQ', 3, 1, 7) + metadata + shapes + descriptor
        self.assertEqual(checkpoint.read_bytes(), expected_header + bytes(-len(expected_header) % 32) + weights)

    def put_files(self, part):
        location = self.home / resources.COMPONENTS[part][0]
        for path, data in component_files(part).items():
            destination = location / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)

    def configure(self, **bodies):
        manifest = {part: dict(url=f'https://example.invalid/{part}', bytes=len(data), sha256=sha256(data).hexdigest())
                    for part, data in bodies.items()}
        self.index.write_text(json.dumps(manifest), encoding='utf-8')

    def transfer(self):
        until = monotonic() + 5
        while monotonic() < until:
            result = self.downloads.snapshot()['download']
            if result['status'] not in resources.BUSY_STATES:
                return result
            sleep(0.01)
        self.fail('Resource transfer did not finish.')

    def pack(self, key):
        return next(pack for pack in self.downloads.snapshot()['packs'] if pack['id'] == key)

    @unittest.skipUnless('speakers' in resources.PACKS, 'Desktop speaker pack')
    def test_speakers_are_optional_and_independent(self):
        sources = resources.ResourceDownloads(self.home).sources()
        self.assertIn('speakers', sources)
        for key in ('default', 'reference'):
            self.assertNotIn('speakers', resources.PACKS[key][2])
        self.put_files('cohere-nano')
        self.assertFalse(self.pack('speakers')['available'])
        self.put_files('speakers')
        self.assertTrue(self.pack('speakers')['available'])
        self.downloads.remove('speakers')
        self.assertFalse(self.pack('speakers')['available'])
        self.assertTrue(resources.installed_component(self.home, 'cohere-nano'))

    @unittest.skipUnless('higgs' in resources.PACKS, 'Higgs runs on Windows')
    def test_higgs_requires_app_pack_and_uses_standard_download(self):
        self.put_files('higgs-runtime')
        weights = archive(component_files('higgs'))
        self.configure(higgs=weights)
        pack = self.pack('higgs')
        self.assertFalse(pack['available'])
        self.assertTrue(pack['downloadable'])
        self.assertEqual(pack['bytes'], len(weights))

        class Response(BytesIO):
            def geturl(self):
                return 'https://example.invalid/higgs'

        with patch.object(resources, 'urlopen', return_value=Response(weights)) as request:
            self.downloads.start('higgs')
            self.assertEqual(self.transfer()['status'], 'complete')
        request.assert_called_once_with('https://example.invalid/higgs', timeout=30)
        self.assertTrue(self.pack('higgs')['available'])
        self.downloads.remove('higgs')
        self.assertEqual(self.transfer()['status'], 'removed')
        self.assertFalse(self.pack('higgs')['available'])

    def test_qwen_modes_report_only_their_own_missing_files_and_share_runtime(self):
        self.put_files('qwen3_design')
        self.put_files('qwen-runtime')
        base = archive(component_files('qwen3'))
        self.configure(qwen3=base)
        self.assertTrue(self.pack('qwen3_design')['available'])
        self.assertTrue(self.pack('qwen3')['partial'])
        self.assertEqual(self.pack('qwen3')['bytes'], len(base))

        class Response(BytesIO):
            def geturl(self):
                return 'https://example.invalid/qwen3'

        with patch.object(resources, 'urlopen', return_value=Response(base)) as request:
            self.downloads.start('qwen3')
            self.assertEqual(self.transfer()['status'], 'complete')
        request.assert_called_once_with('https://example.invalid/qwen3', timeout=30)
        self.assertTrue(self.pack('qwen3')['available'])
        self.assertTrue(self.pack('qwen3_design')['available'])

    def test_ffmpeg_repair_preserves_models_runtime_and_other_tools(self):
        for key in ('default', 'reference', 'chatterbox'):
            for part in resources.PACKS[key][2]:
                self.put_files(part)
        tools = self.home / resources.TOOLS_ROOT
        binary = tools / resources.FFMPEG
        other_files = {p: (p.stat(), p.read_bytes()) for p in self.home.rglob('*') if p.is_file() and p != binary}

        class Response(BytesIO):
            def geturl(self):
                return 'https://example.invalid/ffmpeg'

        for zipped in (False, True):
            with self.subTest(zipped=zipped):
                data = b'newfile'  # Same length as the stale fixture.
                binary.write_bytes(b'fixture')
                probe = resources.tool_name('ffprobe')
                body = archive({resources.FFMPEG: data, probe: b'changed'}) if zipped else data
                asset = dict(name='tools.zip' if zipped else resources.FFMPEG, executable=True,
                             url='https://example.invalid/ffmpeg', bytes=len(body), sha256=sha256(body).hexdigest())
                if zipped:
                    asset.update(extract=[resources.FFMPEG, probe], ffmpeg_sha256=sha256(data).hexdigest())
                extra = dict(name='deno', url='https://example.invalid/deno', bytes=1, sha256='0' * 64)
                self.index.write_text(json.dumps({'tools': {'files': [extra, asset]}}))
                self.assertEqual(self.downloads.snapshot()['base']['missing'], ['FFmpeg'])
                self.assertEqual(self.pack('reference')['bytes'], len(body))
                self.assertTrue(self.pack('default')['downloadable'])
                self.assertTrue(self.pack('chatterbox')['available'])
                with patch.object(resources, 'urlopen', return_value=Response(b'x' * len(body))):
                    self.downloads.start('reference')
                    self.assertEqual(self.transfer()['status'], 'error')
                self.assertEqual(binary.read_bytes(), b'fixture')
                with patch.object(resources, 'urlopen', return_value=Response(body)) as request:
                    self.downloads.start('default')
                    result = self.transfer()
                    self.assertEqual(result['status'], 'complete', result)
                    self.downloads.start('reference')
                    request.assert_called_once_with(asset['url'], timeout=30)
                self.assertTrue(self.pack('reference')['available'])
                self.assertTrue(self.downloads.snapshot()['base']['url'])
                self.assertEqual(binary.read_bytes(), data)
                for path, (before, content) in other_files.items():
                    self.assertEqual(path.stat().st_ino, before.st_ino)
                    self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)
                    self.assertEqual(path.read_bytes(), content)

    def test_failed_component_preserves_prior_install_and_can_be_retried(self):
        self.put_files('tools')
        model = archive(component_files('cohere'))
        runtime = archive(component_files('cohere-runtime'))
        self.configure(**{'cohere': model, 'cohere-runtime': runtime})

        class Response(BytesIO):
            def geturl(self):
                return 'https://example.invalid/pack'

        with patch.object(resources, 'urlopen', side_effect=[Response(model), Response(b'broken')]):
            self.downloads.start('reference')
            self.assertEqual(self.transfer()['status'], 'error')
        self.assertTrue(self.pack('reference')['partial'])
        self.assertEqual(self.pack('reference')['bytes'], len(runtime))
        self.assertEqual(self.pack('reference')['cached_bytes'], len(b'broken'))
        self.downloads = resources.ResourceDownloads(self.home, self.index)
        with patch.object(resources, 'urlopen', return_value=Response(runtime)) as request:
            self.downloads.start('reference')
            self.assertEqual(self.transfer()['status'], 'complete')
        self.assertEqual(request.call_args.args[0].get_header('Range'), 'bytes=6-')
        self.assertTrue(resources.reference_available(self.home))

    def test_interrupted_download_resumes_at_persisted_offset(self):
        data = archive(component_files('cohere'))
        offset = 64
        self.put_files('cohere-runtime')
        self.put_files('tools')
        self.configure(**{'cohere': data})

        class Response(BytesIO):
            def geturl(self):
                return 'https://example.invalid/cohere'

        with patch.object(resources, 'urlopen', return_value=Response(data[:offset])):
            self.downloads.start('reference')
            self.assertEqual(self.transfer()['status'], 'error')

        self.downloads = resources.ResourceDownloads(self.home, self.index)
        self.assertEqual(self.pack('reference')['cached_bytes'], offset)
        remainder = Response(data[offset:])
        remainder.status = 206
        remainder.headers = {'Content-Range': f'bytes {offset}-{len(data) - 1}/{len(data)}'}
        with patch.object(resources, 'urlopen', return_value=remainder) as request:
            self.downloads.start('reference')
            self.assertEqual(self.transfer()['status'], 'complete')
        self.assertEqual(request.call_args.args[0].get_header('Range'), f'bytes={offset}-')
        self.assertFalse(self.downloads.cache('cohere').exists())

    def test_video_skips_reference_when_the_pack_is_missing(self):
        lesson = self.home / 'lesson'
        lesson.mkdir()
        (lesson / 'transcript.json').write_text('{}', encoding='utf-8')
        with patch.object(workflow, 'INSTALL_ROOT', self.home), patch.object(workflow, 'asr_worker') as worker, \
                redirect_stdout(StringIO()) as log:
            workflow.reference_transcript(lesson / 'video.mp4', 1000)
        worker.assert_not_called()
        self.assertIn('Model: reference skipped pack-missing', log.getvalue())

    def test_cohere_packs_share_runtime_and_can_be_removed_independently(self):
        for part in set(resources.PACKS['default'][2]) | set(resources.PACKS['reference'][2]):
            self.put_files(part)
        self.assertTrue(self.pack('default')['available'])
        self.assertTrue(self.pack('reference')['available'])
        self.downloads.remove('reference')
        self.assertTrue(self.pack('default')['available'])
        self.assertFalse(self.pack('reference')['available'])
        self.put_files('cohere')
        self.downloads.remove('default')
        self.assertTrue(self.pack('reference')['available'])
        self.assertTrue(resources.base_status(self.home, 'full', tools={})['url'])
        self.assertFalse(resources.base_status(self.home, 'nano')['video'])
        self.assertFalse(resources.base_status(self.home, 'both')['video'])
        self.downloads.remove('reference')
        self.assertFalse(resources.installed_component(self.home, 'cohere-runtime'))

    def test_default_pack_installs_online_files_and_can_be_removed(self):
        manifest = {}
        payloads = {}
        for part in resources.PACKS['default'][2]:
            files = []
            for name, body in component_files(part).items():
                url = f'https://example.invalid/{part}/{name}'
                files.append(dict(name=name, url=url, bytes=len(body), sha256=sha256(body).hexdigest()))
                payloads[url] = body
            manifest[part] = dict(files=files)
        class Response(BytesIO):
            def __init__(self, url):
                super().__init__(payloads[url])
                self.url = url

            def geturl(self):
                return self.url

        self.index.write_text(json.dumps(manifest), encoding='utf-8')
        self.assertFalse(resources.base_status(self.home)['video'])
        with patch.object(resources, 'urlopen', side_effect=lambda url, timeout: Response(url)) as request:
            self.downloads.start('default')
            transfer = self.transfer()
        self.assertEqual(transfer['status'], 'complete')
        self.assertEqual(transfer['received'], sum(map(len, payloads.values())))
        self.assertEqual(request.call_count, len(payloads))
        self.assertTrue(self.downloads.snapshot()['base']['url'])
        self.downloads.remove('default')
        self.assertFalse(self.pack('default')['available'])
        self.assertTrue(self.pack('default')['downloadable'])

    def test_removing_one_qwen_mode_preserves_other_mode_and_shared_runtime(self):
        for part in ('qwen3', 'qwen3_design', 'qwen-runtime'):
            self.put_files(part)
        projects = self.home / 'Projects/asr'
        projects.mkdir(parents=True)
        (projects / 'lesson.txt').write_text('saved lesson', encoding='utf-8')
        self.downloads.remove('qwen3')
        self.assertFalse(self.pack('qwen3')['removable'])
        self.assertTrue(self.pack('qwen3_design')['available'])
        self.downloads.remove('qwen3_design')
        self.assertFalse(resources.installed_component(self.home, 'qwen-runtime'))
        self.assertTrue((projects / 'lesson.txt').is_file())


if __name__ == '__main__':
    unittest.main()
