import http.client
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import wave
import unittest
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_paths
import server as app
import storage
import tts_library
import tts_workflow
import tts_worker


class LocalAppTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.patch = patch.object(app, 'ROOT', self.root)
        self.patch.start()
        (self.root / 'app').mkdir()
        (self.root / 'app' / 'catalog.js').write_text('window.listeningCatalog = [];', encoding='utf-8')
        self.lesson = self.root / 'app' / 'Projects' / 'asr' / 'A lesson'
        self.lesson.mkdir(parents=True)
        (self.lesson / 'index.html').write_text('lesson', encoding='utf-8')
        (self.lesson / 'video.webm').write_bytes(bytes(range(100)))
        self.jobs = app.Jobs(self.root / 'app' / '.state')
        self.server = app.LocalServer(('127.0.0.1', 0), self.jobs)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.patch.stop()
        self.temporary.cleanup()

    def request(self, path, data=None, headers=None, method=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        supplied = {'Origin': self.server.origin, **(headers or {})}
        connection.request(method or ('POST' if data is not None else 'GET'), path, body=data, headers=supplied)
        response = connection.getresponse()
        result = (response.status, dict(response.getheaders()), response.read())
        connection.close()
        return result

    def test_watch_progress_survives_restart_and_ignores_an_older_write(self):
        route = '/api/watch-progress'
        with patch.object(app, 'catalog', return_value=[dict(folder=self.lesson.name)]):
            data = dict(folder=self.lesson.name, time=69.5, finished=False, updated=20)
            self.assertEqual(self.request(route, json.dumps(data).encode())[0], 200)
            self.assertEqual(self.request(route, json.dumps(dict(data, time=5, updated=10)).encode())[0], 200)
            self.assertEqual(self.request(route, json.dumps(dict(data, folder='missing')).encode())[0], 400)
        expected = {self.lesson.name: dict(time=69.5, finished=False, updated=20)}
        self.assertEqual(json.loads(self.request(route)[2]), expected)
        self.assertEqual(app.Jobs(self.jobs.directory).watch_progress(), expected)

    def test_storage_previews_and_removes_only_selected_leftovers(self):
        state = self.jobs.directory
        log = state / ('a' * 32 + '.log')
        log.write_bytes(b'error')
        temp = state / ('b' * 32)
        temp.mkdir()
        media = temp / 'video.mp4'
        media.write_bytes(b'123456')
        for path in (media, temp):
            os.utime(path, (1, 1))
        unfinished = self.lesson.parent / 'Recording.incomplete'
        unfinished.mkdir()
        (unfinished / 'transcript.json').write_bytes(b'{}')
        staging = self.lesson.parent / '.preparing-old'
        staging.mkdir()
        os.utime(staging, (1, 1))
        groups = json.loads(self.request('/api/storage')[2])['groups']
        self.assertEqual([(g['kind'], g['bytes']) for g in groups],
                         [('logs', 5), ('temporary', 6), ('unfinished', 0), ('unfinished', 2)])
        selection = dict(ids=[group['id'] for group in groups[:2]], confirmed=True)
        log.write_bytes(b'new log')
        status, _, _ = self.request('/api/storage/cleanup', json.dumps(selection).encode())
        self.assertEqual(status, 409)
        self.assertTrue(temp.exists())
        groups = json.loads(self.request('/api/storage')[2])['groups']
        selection['ids'] = [group['id'] for group in groups[:2]]
        status, _, body = self.request('/api/storage/cleanup', json.dumps(selection).encode())
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), dict(bytes=13, failed=0))
        self.assertFalse(log.exists())
        self.assertFalse(temp.exists())
        self.assertTrue(unfinished.exists())
        self.assertTrue(staging.exists())
        self.assertTrue(self.lesson.exists())
        groups = json.loads(self.request('/api/storage')[2])['groups']
        selected = next(group for group in groups if group['label'] == 'Recording')
        status, _, body = self.request('/api/storage/cleanup',
                                       json.dumps(dict(ids=[selected['id']], confirmed=True)).encode())
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), dict(bytes=2, failed=0))
        self.assertFalse(unfinished.exists())
        self.assertTrue(staging.exists())

    def test_job_log_preserves_start_and_latest_output_under_limit(self):
        stream = io.BytesIO()
        log = storage.JobLog(stream, limit=512)
        log.write('START\n')
        for _ in range(100):
            log.write('Lỗi xảy ra khi đọc video\n')
            self.assertLessEqual(len(stream.getvalue()), 512)
        log.write('FINAL ERROR\n')
        saved = stream.getvalue().decode('utf-8')
        self.assertTrue(saved.startswith('START\n'))
        self.assertTrue(saved.endswith('FINAL ERROR\n'))
        self.assertIn('Older log output omitted', saved)

    def test_video_export_streams_a_self_contained_zip_with_bilingual_subtitles(self):
        data = dict(schema='english-listening/1', title='A lesson', media='video.webm', duration_ms=2000,
                    input={'path': r'D:\Private\source.webm'},
                    cues=[dict(id='first', en='Hello', vi='Xin chào', start_ms=100, end_ms=1500,
                               words=[dict(text='Hello', start_ms=100, end_ms=1500)])])
        saved = self.lesson / 'transcript.json'
        saved.write_text(json.dumps(data), encoding='utf-8')
        route = '/api/projects/export?folder=A%20lesson'
        status, headers, content = self.request(route)
        self.assertEqual(status, 200)
        self.assertIn("filename*=UTF-8''A%20lesson.zip", headers['Content-Disposition'])
        with ZipFile(io.BytesIO(content)) as export:
            self.assertEqual(set(export.namelist()), {
                'A lesson/index.html', 'A lesson/video.webm',
                'A lesson/subtitles.srt', 'A lesson/transcript.json',
            })
            self.assertEqual(export.read('A lesson/video.webm'), (self.lesson / 'video.webm').read_bytes())
            page = export.read('A lesson/index.html').decode('utf-8')
            self.assertIn('src="./video.webm"', page)
            self.assertIn('Xin chào', page)
            self.assertIn('<style>', page)
            self.assertNotIn('../../../player.js', page)
            self.assertIn('00:00:00,100 --> 00:00:01,500\nHello\nXin chào',
                          export.read('A lesson/subtitles.srt').decode('utf-8'))
            self.assertNotIn('input', json.loads(export.read('A lesson/transcript.json')))
        self.assertEqual((self.lesson / 'index.html').read_text(encoding='utf-8'), 'lesson')
        self.assertEqual(json.loads(saved.read_text(encoding='utf-8')), data)
        self.assertEqual(self.request('/api/projects/export?folder=..%2FA%20lesson')[0], 404)

    def test_portable_app_serves_projects_and_persists_catalog_outside_source(self):
        home = self.root / 'Installed App'
        project = home / 'Projects' / 'asr' / 'Portable clip'
        project.mkdir(parents=True)
        (project / 'index.html').write_text('portable player', encoding='utf-8')
        (project / 'video.webm').write_bytes(b'portable media')
        (project / 'transcript.json').write_text('{}', encoding='utf-8')
        state = home / 'Projects' / '.state'
        state.mkdir()
        catalog = state / 'catalog.js'
        catalog.write_text('window.listeningCatalog = [{"folder":"Portable clip"}];', encoding='utf-8')
        with patch.object(app_paths, 'INSTALL_ROOT', home), patch.object(app, 'INSTALL_ROOT', home):
            self.assertEqual(json.loads(self.request('/api/health')[2])['root'], str(home))
            self.assertEqual(self.request('/app/Projects/asr/Portable%20clip/index.html')[2], b'portable player')
            code, _, body = self.request('/app/Projects/asr/Portable%20clip/video.webm', headers={'Range':'bytes=0-7'})
            self.assertEqual((code, body), (206, b'portable'))
            self.assertEqual(self.request('/app/catalog.js')[2], catalog.read_bytes())
            self.assertEqual(self.request('/app/Projects/.state/catalog.js')[0], 404)
            self.assertEqual(self.request('/api/projects/delete', b'{"folder":"Portable clip","confirmed":true}')[0], 200)
            self.assertEqual(json.loads(self.request('/api/catalog')[2]), [])
        self.assertFalse(project.exists())
        self.assertTrue(self.lesson.is_dir())

    def test_streaming_video_ranges_and_private_files(self):
        status, headers, _ = self.request('/Projects/A%20lesson/index.html')
        self.assertEqual(status, 308)
        self.assertEqual(headers['Location'], '/app/Projects/asr/A%20lesson/index.html')
        status, headers, data = self.request('/app/Projects/asr/A%20lesson/video.webm', headers={'Range': 'bytes=20-29'})
        self.assertEqual(status, 206)
        self.assertEqual(data, bytes(range(20, 30)))
        self.assertEqual(headers['Content-Range'], 'bytes 20-29/100')
        self.assertEqual(self.request('/app/Projects/asr/A%20lesson/video.webm', headers={'Range':'bytes=-4'})[2], bytes(range(96, 100)))
        self.assertEqual(self.request('/app/Projects/asr/A%20lesson/video.webm', headers={'Range':'bytes=100-'})[0], 416)
        self.assertEqual(self.request('/app/Projects/asr/A%20lesson/video.webm', method='HEAD')[2], b'')
        for path in ('/app/server.py', '/app/.state/job.json', '/../AGENTS.md', '/app/Projects/asr/A%20lesson/../../app/server.py'):
            self.assertEqual(self.request(path)[0], 404)

    def test_delete_project_requires_confirmation_and_removes_entire_folder(self):
        (self.lesson / 'transcript.json').write_text('{}', encoding='utf-8')
        nested = self.lesson / 'audio' / 'chunk.wav'
        nested.parent.mkdir()
        nested.write_bytes(b'audio')
        entries = [dict(folder='A lesson', title='A lesson'), dict(folder='Keep this', title='Keep this')]
        catalog_path = self.root / 'app' / 'catalog.js'
        catalog_path.write_text('window.listeningCatalog = ' + json.dumps(entries) + ';', encoding='utf-8')
        payload = json.dumps(dict(folder='A lesson', confirmed=True)).encode()
        self.assertEqual(self.request('/api/projects/delete', b'{"folder":"A lesson"}')[0], 400)
        self.assertEqual(self.request('/api/projects/delete', payload, {'Origin':'https://example.org'})[0], 403)
        self.assertTrue(nested.is_file())
        self.jobs.reserve('work in progress')
        self.assertEqual(self.request('/api/projects/delete', payload)[0], 409)
        self.jobs.update(status='complete', lesson='A lesson')
        status, _, body = self.request('/api/projects/delete', payload)
        self.assertEqual(status, 200)
        self.assertFalse(self.lesson.exists())
        self.assertEqual(json.loads(body)['catalog'], entries[1:])
        self.assertEqual(app.catalog(), entries[1:])
        self.assertIsNone(self.jobs.snapshot())
        self.assertTrue((self.root / 'app' / 'Projects' / 'asr').is_dir())

    def test_delete_project_rejects_paths_outside_library(self):
        for name in ('..', '.', '../A lesson', 'D:\\private', 'A lesson/child', 'A lesson\\child', ''):
            payload = json.dumps(dict(folder=name, confirmed=True)).encode()
            self.assertEqual(self.request('/api/projects/delete', payload)[0], 400)
        # Even a catalog entry pointing through a filesystem link cannot authorize an outside delete.
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'precious.txt').write_text('keep', encoding='utf-8')
        alias = self.lesson.parent / 'Alias'
        try:
            alias.symlink_to(outside, target_is_directory=True)
        except OSError:
            return
        (self.root / 'app' / 'catalog.js').write_text('window.listeningCatalog = [{"folder":"Alias"}];', encoding='utf-8')
        self.assertEqual(self.request('/api/projects/delete', b'{"folder":"Alias","confirmed":true}')[0], 400)
        self.assertTrue((outside / 'precious.txt').is_file())

    def test_url_validation_origin_and_single_job(self):
        self.assertEqual(self.request('/api/create/url', b'{"url":"file:///secret"}')[0], 400)
        self.assertEqual(self.request('/api/create/url', b'{"url":"https://example.com/video"}', {'Origin':'https://example.org'})[0], 403)
        self.assertIsNone(self.jobs.snapshot())
        with patch.object(self.jobs, 'start') as start:
            self.assertEqual(self.request('/api/create/url', b'{"url":"https://example.com/video","asr_mode":"invalid"}')[0], 400)
            status, _, data = self.request('/api/create/url', b'{"url":"https://example.com/video","asr_mode":"full"}')
            self.assertEqual(status, 202)
            start.assert_called_once_with('https://example.com/video')
            job = json.loads(data)['job']
            self.assertEqual(job['status'], 'running')
            self.assertEqual(job['asr_mode'], 'full')
            self.assertEqual(job['language'], 'en')
            self.assertEqual(self.request('/api/create/url', b'{"url":"https://example.com/second"}')[0], 409)
        self.assertEqual(json.loads(self.request('/api/job')[2])['job']['id'], job['id'])

    def test_video_upload_keeps_bytes_and_safe_path(self):
        payload = bytes(range(256)) * 10000
        with patch.object(self.jobs, 'start') as start:
            status, _, data = self.request('/api/create/video?name=..%2FOriginal%20video.mp4&asr_mode=nano&language=vi', payload)
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(data)['job']['asr_mode'], 'nano')
            self.assertEqual(json.loads(data)['job']['language'], 'vi')
            target = start.call_args.args[0]
            self.assertTrue(target.is_relative_to(self.jobs.directory))
            self.assertEqual(target.read_bytes(), payload)
            self.assertIn('Original video', target.stem)
        self.jobs.update(status='error')
        self.assertEqual(self.request('/api/create/video?name=program.exe', b'data')[0], 400)

    def test_text_transcript_keeps_original_and_requires_confirmed_deletion(self):
        source = self.root / 'Bản ghi.01.m4a'
        source.write_bytes(b'original')
        payload = json.dumps(dict(path=str(source), asr_mode='full', language='vi', speaker_count='2')).encode()
        route = '/api/create/read'
        with patch.object(app, 'IMPORT_TOKEN', 'native'), patch.object(self.jobs, 'start') as start:
            self.assertEqual(self.request(route, payload)[0], 403)
            code, _, response = self.request(route, payload, {'X-Speak-King-Import': 'native'})
            self.assertEqual(code, 202)
            start.assert_called_once_with(source)
        job = json.loads(response)['job']
        self.assertEqual(job['speaker_count'], 2)
        item_id = job['id']
        output = self.jobs.directory / (item_id + '.txt')
        process = MagicMock()
        process.__enter__.return_value = process
        process.wait.return_value = 0
        output.write_text('Chào buổi sáng.', encoding='utf-8')
        with patch.object(app.subprocess, 'Popen', return_value=process) as launch:
            self.jobs.run(str(source))
        self.assertEqual(launch.call_args.args[0][-8:],
                         ['--asr-mode', 'full', '--text-output', str(output), '--language', 'vi', '--speaker-count', '2'])
        self.assertFalse(output.exists())
        self.assertEqual(self.jobs.snapshot()['status'], 'complete')
        self.assertEqual(json.loads(self.request('/api/transcripts')[2])[0]['name'], source.name)

        detail = '/api/transcripts/' + item_id
        self.assertEqual(json.loads(self.request(detail)[2])['text'], 'Chào buổi sáng.')
        delete = '/api/transcripts/delete'
        self.assertEqual(self.request(delete, json.dumps(dict(id=item_id)).encode())[0], 400)
        self.assertEqual(self.request(delete, b'{"id":"../outside","confirmed":true}')[0], 400)
        self.assertEqual(self.request(detail)[0], 200)
        self.assertEqual(self.request(delete, json.dumps(dict(id=item_id, confirmed=True)).encode())[0], 200)
        self.assertEqual(self.request(detail)[0], 404)
        self.assertIsNone(app.Jobs(self.jobs.directory).snapshot())
        self.assertEqual(source.read_bytes(), b'original')
        self.assertTrue((self.lesson / 'video.webm').exists())

    def test_text_upload_accepts_speaker_detection_off(self):
        with patch.object(self.jobs, 'start'):
            route = '/api/create/text?name=recording.wav&asr_mode=nano&language=auto'
            self.assertEqual(self.request(route + '&speaker_count=-1', b'audio')[0], 400)
            status, _, response = self.request(route + '&speaker_count=0', b'audio')
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(response)['job']['speaker_count'], 0)

    def test_text_upload_checks_options_and_cleans_up_on_failure(self):
        with patch.object(self.jobs, 'start') as start:
            route = '/api/create/text?name=clip.mp3'
            for options in ('&asr_mode=both', '&asr_mode=nano&language=invalid'):
                self.assertEqual(self.request(route + options, b'audio')[0], 400)
            self.assertEqual(self.request(route + '&asr_mode=nano', b'audio')[0], 202)
            uploaded = start.call_args.args[0]
        self.assertEqual(uploaded.read_bytes(), b'audio')
        with patch.object(app.subprocess, 'Popen', side_effect=OSError('failure')):
            self.jobs.run(str(uploaded))
        self.assertFalse(uploaded.parent.exists())
        self.assertEqual(self.jobs.snapshot()['status'], 'error')
        self.assertEqual(json.loads(self.request('/api/transcripts')[2]), [])

    def test_move_requires_native_authorization_and_passes_selected_file_to_worker(self):
        from workflow import local_source_stamp

        selected = self.root / 'Original video.mp4'
        selected.write_bytes(b'video bytes')
        route = '/api/create/move'
        payload = json.dumps({'path': str(selected), 'asr_mode': 'full', 'language': 'auto'}).encode()
        with patch.object(app, 'IMPORT_TOKEN', 'native-test-token'), patch.object(self.jobs, 'start') as start:
            self.assertEqual(self.request(route, payload)[0], 403)
            self.assertIsNone(self.jobs.snapshot())
            headers = {'X-Speak-King-Import': 'native-test-token', 'Origin': ''}
            status, _, data = self.request(route, payload, headers=headers)
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(data)['job']['asr_mode'], 'full')
            self.assertEqual(json.loads(data)['job']['language'], 'auto')
            start.assert_called_once_with(selected.resolve(), source_stamp=local_source_stamp(selected))
        self.assertTrue(selected.is_file())

    def test_native_workflow_moves_the_video_only_after_rendering(self):
        import workflow

        selected = self.root / 'Original video.mp4'
        selected.write_bytes(b'original')
        stamp = workflow.local_source_stamp(selected)
        model = MagicMock()
        word = workflow.Word('hello', 0, 250)
        projects = self.root / 'video projects'

        def path_for_media(source, folder, wave, *, importing, hevc_tags, webm_codecs):
            self.assertTrue(importing)
            self.assertEqual(hevc_tags, ('hev1',))
            return folder / 'video.mp4', None

        with patch.object(workflow, 'convert', side_effect=path_for_media), \
                patch.object(workflow, 'transcribe', return_value=([word], 250)), \
                patch.object(workflow, 'reference_transcript'), patch.object(workflow, 'render') as render:
            render.side_effect = OSError('Could not render')
            with self.assertRaisesRegex(OSError, 'Could not render'):
                workflow.prepare(selected, projects, open_page=False, primary=model, source_stamp=stamp, hevc_tags=('hev1',))
            self.assertEqual(selected.read_bytes(), b'original')
            render.side_effect = lambda *args, **kwargs: selected.write_bytes(b'replaced during import')
            with self.assertRaisesRegex(ValueError, 'changed during processing'):
                workflow.prepare(selected, projects, open_page=False, primary=model, source_stamp=stamp, hevc_tags=('hev1',))
            self.assertEqual(selected.read_bytes(), b'replaced during import')
            render.side_effect = None
            workflow.prepare(selected, projects, open_page=False, primary=model,
                             source_stamp=workflow.local_source_stamp(selected), hevc_tags=('hev1',))
        self.assertFalse(selected.exists())
        self.assertEqual(next(projects.glob('*/video.mp4')).read_bytes(), b'replaced during import')

    def test_native_move_across_drives_preserves_source_if_copy_is_incomplete(self):
        from errno import EXDEV
        from workflow import local_source_stamp, move_selected_video

        selected = self.root / 'original.mp4'
        destination = self.root / 'video.mp4'
        selected.write_bytes(b'original')
        stamp = local_source_stamp(selected)
        with patch.object(Path, 'rename', side_effect=OSError(EXDEV, 'Different drives')):
            with patch('workflow.shutil.copy2', side_effect=lambda *args: destination.write_bytes(b'x')):
                with self.assertRaisesRegex(ValueError, 'while copying'):
                    move_selected_video(selected, destination, stamp)
            self.assertEqual(selected.read_bytes(), b'original')
            move_selected_video(selected, destination, stamp)
        self.assertFalse(selected.exists())
        self.assertEqual(destination.read_bytes(), b'original')

    def test_asr_mode_selects_primary_and_only_both_runs_after_publication(self):
        import workflow

        projects = self.root / 'matches'
        for mode, role in app_paths.ASR_MODES.items():
            with self.subTest(mode=mode):
                source = self.root / (mode + '.mp4')
                source.write_bytes(b'video')
                called = []

                def render(transcript, **_):
                    called.append('render')
                    transcript.with_name('index.html').write_text('ready', encoding='utf-8')

                def reference(media, duration, wave):
                    self.assertTrue(media.is_file())
                    self.assertTrue(media.with_name('index.html').is_file())
                    called.append('reference')

                with patch.object(workflow, 'convert', side_effect=lambda source, folder, *a, **kw: (folder / 'video.mp4', None)), \
                        patch.object(workflow, 'asr_worker') as worker, patch.object(workflow, 'render', side_effect=render), \
                        patch.object(workflow, 'transcribe', return_value=([workflow.Word('hello', 0, 250)], 250)), \
                        patch.object(workflow, 'reference_transcript', side_effect=reference):
                    workflow.prepare(source, projects, open_page=False, mode=mode)
                worker.assert_called_once_with(role)
                data = json.loads((projects / mode / 'transcript.json').read_text(encoding='utf-8'))
                self.assertEqual(data['model'], app_paths.COHERE_MODELS[role].lower())
                self.assertEqual(called, ['render', 'reference'] if mode == 'both' else ['render'])

    def test_runner_uses_existing_workflow_and_exposes_ready_before_reference(self):
        self.jobs.reserve('video link')
        page = self.lesson / 'index.html'
        self.jobs.consume('App: ' + str(page))
        self.assertEqual(self.jobs.snapshot()['lesson'], 'A lesson')
        self.assertEqual(self.jobs.snapshot()['status'], 'running')

        process = MagicMock()
        process.__enter__.return_value = process
        process.stdout = io.StringIO('App: ' + str(page) + '\n[Reference] Transcribing reference\n')
        process.wait.return_value = 0
        with patch.object(app.subprocess, 'Popen', return_value=process) as launch:
            self.jobs.run('https://example.com/video')
        command = launch.call_args.args[0]
        self.assertEqual(command, [sys.executable, '-B', '-u', str(self.root / 'app' / 'workflow.py'),
                                   'https://example.com/video', '--no-open', '--language', 'en'])
        self.assertEqual(self.jobs.snapshot()['status'], 'complete')
        self.assertEqual(self.jobs.snapshot()['lesson'], 'A lesson')

    def test_video_stop_and_dismiss_keep_the_source_and_clear_interrupted_status(self):
        source = self.root / 'Original.mp4'
        source.write_bytes(b'original')
        job = self.jobs.reserve(source.name)
        payload = json.dumps({'id': job['id']}).encode()
        upload = self.jobs.directory / job['id']
        upload.mkdir()
        (upload / 'partial.mp4').write_bytes(b'partial')
        self.assertEqual(self.request('/api/create/dismiss', payload)[0], 409)
        self.assertEqual(self.request('/api/create/stop', b'{"id":"other"}')[0], 409)
        status, _, body = self.request('/api/create/stop', payload)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['job']['stopping'])
        self.assertEqual(self.jobs.snapshot()['status'], 'running')

        # Reopening after an interruption completes the cleanup before showing the task.
        self.jobs = self.server.jobs = app.Jobs(self.jobs.directory)
        self.assertEqual(self.jobs.snapshot()['status'], 'stopped')
        self.assertFalse(upload.exists())
        self.assertEqual(self.request('/api/create/dismiss', payload)[0], 200)
        self.assertIsNone(app.Jobs(self.jobs.directory).snapshot())
        self.assertEqual(source.read_bytes(), b'original')

    def test_model_events_keep_video_stage_and_progress(self):
        self.jobs.reserve('video link')
        self.jobs.consume('[download] 20.5% of 20 MiB')
        self.jobs.consume('Model: nano loading')
        self.jobs.consume('Model: reference loading')
        self.jobs.consume('[Cohere] Loading on GPU')
        self.jobs.consume('Model: nano ready')
        self.jobs.consume('Model: reference ready')
        status = self.jobs.snapshot()
        self.assertEqual(status['stage'], 'download')
        self.assertEqual(status['percentages']['video'], 20.5)
        self.assertEqual(status['models']['nano']['status'], 'ready')
        self.assertEqual(status['models']['reference']['status'], 'ready')

        self.jobs.consume('Extracting audio ...')
        self.jobs.consume('Video: ready for transcription')
        self.jobs.consume('Model: nano transcribing')
        self.jobs.consume('[3/4] Transcribing: 00:00:10 / 00:00:20 (50.0%)')
        self.jobs.consume('Model: reference error Could not load')
        status = self.jobs.snapshot()
        self.assertEqual(status['stage'], 'nano')
        self.assertEqual(status['percentages']['nano'], 50)
        self.assertEqual(status['models']['reference'], {'status':'error', 'detail':'Could not load'})

    def test_video_progress_does_not_replace_transcription(self):
        self.jobs.reserve('video link', asr_mode='full')
        for line in ('Extracting audio ...', 'Video: ready for transcription',
                     '[1/4] Preparing MP4 (VideoToolbox): (22.5%)', '[3/4] Transcribing: (40%)',
                     '[1/4] Preparing MP4 (VideoToolbox): (31%)'):
            self.jobs.consume(line)
        status = self.jobs.snapshot()
        self.assertEqual(status['stage'], 'full')
        self.assertEqual(status['video_stage'], 'preparing')
        self.assertEqual(status['percentages'], {'full': 40, 'video': 31})
        self.jobs.consume('Video: prepared')
        self.assertEqual(self.jobs.snapshot()['video_stage'], 'prepared')
        self.assertEqual(app.supported_webm('av1-opus,invalid'), ['av1-opus'])

    def test_delete_audio_requires_confirmation_and_removes_only_the_selected_pair(self):
        projects = self.root / 'app' / 'Projects' / 'tts'

        def create_clip(label):
            source = self.root / 'fixture.wav'
            with wave.open(str(source), 'wb') as recording:
                recording.setnchannels(1)
                recording.setsampwidth(2)
                recording.setframerate(16000)
                recording.writeframes(bytes(32000))
            return tts_workflow.commit_audio(source, label, 'chatterbox', projects)

        first, second = create_clip('First clip.'), create_clip('Second clip.')
        day = first.parent.name
        self.jobs.reserve('Test audio', kind='tts')
        self.jobs.update(audio_day=day, audio_ids=[first.stem, second.stem], texts=['First clip.', 'Second clip.'])
        payload = dict(day=day, id=first.stem)
        route = '/api/audio/delete'
        self.assertEqual(self.request(route, json.dumps(payload).encode())[0], 400)
        payload['confirmed'] = True
        self.assertEqual(self.request(route, json.dumps(payload).encode())[0], 409)
        self.jobs.update(status='complete')
        self.assertEqual(self.request(route, json.dumps(dict(payload, id='../escape')).encode())[0], 400)
        self.assertEqual(self.request(route, json.dumps(payload).encode(), {'Origin':'https://example.org'})[0], 403)
        status, _, result = self.request(route, json.dumps(payload).encode())
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(result), {'deleted':first.stem})
        self.assertFalse(first.exists())
        self.assertFalse(first.with_suffix('.wav').exists())
        self.assertTrue(second.with_suffix('.wav').is_file())
        self.assertEqual([clip['id'] for clip in tts_library.entries(projects, day)], [second.stem])
        self.assertEqual(self.jobs.snapshot()['audio_ids'], [second.stem])
        self.assertEqual(self.jobs.snapshot()['texts'], ['Second clip.'])

    def test_failure_retains_watchable_lesson_and_restart_frees_job(self):
        self.jobs.reserve('video')
        self.jobs.consume('App: ' + str(self.lesson / 'index.html'))
        process = MagicMock()
        process.__enter__.return_value = process
        process.stdout = io.StringIO('Error: Reference interrupted\n')
        process.wait.return_value = 1
        with patch.object(app.subprocess, 'Popen', return_value=process):
            self.jobs.run('video')
        self.assertEqual(self.jobs.snapshot()['status'], 'error')
        self.assertEqual(self.jobs.snapshot()['lesson'], 'A lesson')
        self.jobs.reserve('next')
        restarted = app.Jobs(self.jobs.directory)
        self.assertEqual(restarted.snapshot()['status'], 'error')
        restarted.reserve('retry')
        self.assertEqual(restarted.snapshot()['status'], 'running')

    def test_restart_of_published_video_offers_a_reference_retry(self):
        self.jobs.reserve('video')
        self.jobs.consume('App: ' + str(self.lesson / 'index.html'))
        restarted = app.Jobs(self.jobs.directory).snapshot()
        self.assertEqual(restarted['status'], 'complete')
        self.assertEqual(restarted['lesson'], self.lesson.name)
        self.assertEqual(restarted['models']['reference'], {'status':'error', 'detail':'interrupted'})

    def test_tts_request_validation_and_shared_model_lock(self):
        options = [dict(id='chatterbox', name='Chatterbox', available=True)]
        with patch.object(tts_library, 'model_options', return_value=options), patch.object(self.jobs, 'start') as start:
            for text in ('', '/exit', 'Hello\n/model'):
                payload = json.dumps({'model':'chatterbox', 'text':text}).encode()
                self.assertEqual(self.request('/api/create/tts', payload)[0], 400)
            payload = json.dumps({'model':'chatterbox', 'text':'First sentence.\n\nSecond sentence.'}).encode()
            status, _, data = self.request('/api/create/tts', payload)
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(data)['job']['kind'], 'tts')
            request = start.call_args.args[0]
            self.assertEqual(json.loads(request.read_text(encoding='utf-8')), {'model':'chatterbox', 'texts':['First sentence.', 'Second sentence.']})
            self.assertEqual(self.request('/api/create/url', b'{"url":"https://example.com/video"}')[0], 409)
        with self.assertRaises(ValueError):
            tts_library.validate_request({'model':'qwen3', 'text':'\n'.join(['Sentence'] * 21)})

    def test_tts_adapter_preserves_text_model_and_audio_and_http_ranges(self):
        request = self.root / 'app' / '.state' / 'tts-sample' / 'request.json'
        tts_library.write_json(request, {'model':'chatterbox', 'texts':['Original sentence, exactly as entered.']})
        def worker(command, **options):
            scratch = Path(command[-1])
            output = scratch / '01 - Chatterbox.wav'
            with wave.open(str(output), 'wb') as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(24000)
                audio.writeframes(b'\0\0' * 2400)
            self.assertIn('Original sentence, exactly as entered.\n/exit\n', options['stdin'].read())
            self.assertIn('--worker', command)
            process = MagicMock()
            process.__enter__.return_value = process
            process.stdout = io.StringIO('Saved: ' + str(output) + '\n')
            process.wait.return_value = 0
            return process
        projects = self.root / 'app' / 'Projects' / 'tts'
        with patch.object(tts_workflow.subprocess, 'Popen', side_effect=worker):
            tts_workflow.generate(request, projects=projects)
        groups = json.loads(self.request('/api/audio')[2])
        self.assertEqual(groups[0]['count'], 1)
        self.assertEqual(groups[0]['models'], ['Chatterbox'])
        status, _, response = self.request('/api/audio/' + groups[0]['date'])
        self.assertEqual(status, 200)
        item = json.loads(response)[0]
        self.assertEqual(item['text'], 'Original sentence, exactly as entered.')
        self.assertEqual(item['model'], 'chatterbox')
        self.assertEqual(item['duration_ms'], 100)
        status, _, response = self.request(item['url'], headers={'Range':'bytes=0-15'})
        self.assertEqual(status, 206)
        self.assertEqual(response[:4], b'RIFF')
        self.assertEqual(len(response), 16)
        self.assertEqual(self.request(item['url'].replace('.wav', '.json'))[0], 404)
        self.jobs.reserve('TTS', kind='tts')
        metadata = projects / item['date'] / (item['id'] + '.json')
        self.jobs.consume('Audio: ' + str(metadata))
        self.assertEqual(self.jobs.snapshot()['audio_ids'], [item['id']])
        self.assertFalse((request.parent / 'generated').exists())

    def test_tts_catalog_ignores_incomplete_entries(self):
        projects = self.root / 'app' / 'Projects' / 'tts'
        path = projects / '2026-11-30' / ('a' * 32 + '.json')
        tts_library.write_json(path, {'schema':'english-listening/tts/1', 'id':'a'*32, 'date':'2026-11-30', 'media':'a'*32+'.wav'})
        self.assertEqual(tts_library.days(projects), [])
        self.assertEqual(self.request('/api/audio/invalid-date')[0], 400)

    def test_voice_presets_validate_and_are_captured_by_api(self):
        named = tts_library.validate_request({'model':'qwen3_design', 'text':'Hello.',
            'voice_design':{'preset':'Slow shadowing', 'instruction':'ignored, use the named preset'}})
        self.assertEqual(named['voice_design']['instruction'], tts_library.VOICE_PRESETS['Slow shadowing'])
        for settings in ({'preset':'Missing'}, {'preset':'Custom','instruction':''},
                         {'preset':'Custom','instruction':'x' * 2001}):
            with self.assertRaises(ValueError):
                tts_library.validate_voice_design(settings)
        settings = {'preset':'Custom', 'instruction':'A calm female voice with a British accent. Speak slowly.'}
        options = [dict(id='qwen3_design', name='Qwen3 VoiceDesign', available=True)]
        with patch.object(tts_library, 'model_options', return_value=options), patch.object(self.jobs, 'start') as start:
            payload = json.dumps({'model':'qwen3_design','text':'Original spoken sentence.', 'voice_design':settings}).encode()
            self.assertEqual(self.request('/api/create/tts', payload)[0], 202)
            stored = json.loads(start.call_args.args[0].read_text(encoding='utf-8'))
            self.assertEqual(stored['voice_design'], settings)
            self.assertEqual(stored['texts'], ['Original spoken sentence.'])
        response = json.loads(self.request('/api/tts/presets')[2])
        self.assertEqual([item['name'] for item in response['presets']], list(tts_library.VOICE_PRESETS))

    def test_model_controls_share_job_lock_and_expose_live_session(self):
        ready = dict(status='ready', model='qwen3', model_name='Qwen3', pid=123, message='Ready')
        with patch.object(self.jobs.session, 'snapshot', return_value=ready):
            response = json.loads(self.request('/api/job')[2])
            self.assertEqual(response['session'], ready)
            self.assertEqual(json.loads(self.request('/api/tts/session')[2]), ready)
        options = [dict(id='qwen3', name='Qwen3', available=True)]
        with patch.object(tts_library, 'model_options', return_value=options), patch.object(self.jobs, 'start') as start:
            self.assertEqual(self.request('/api/tts/load', b'{"model":"qwen3"}', {'Origin':'https://example.org'})[0], 403)
            status, _, body = self.request('/api/tts/load', b'{"model":"qwen3"}')
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(body)['job']['model'], 'qwen3')
            start.assert_called_once_with('qwen3')
            for path, payload in (('/api/tts/unload', b'{}'), ('/api/create/url', b'{"url":"https://example.com/video"}')):
                self.assertEqual(self.request(path, payload)[0], 409)
            self.jobs.update(status='complete')
            self.assertEqual(self.request('/api/tts/unload', b'{}')[0], 202)
            self.assertEqual(self.jobs.snapshot()['kind'], 'tts_unload')

    def test_asr_releases_resident_tts_before_launch(self):
        self.jobs.reserve('video')
        order = []
        process = MagicMock()
        process.__enter__.return_value = process
        process.stdout = io.StringIO('App: ' + str(self.lesson / 'index.html') + '\n')
        process.wait.return_value = 0
        def launch(*args, **kwargs):
            order.append('asr')
            return process
        with patch.object(self.jobs.session, 'unload', side_effect=lambda: order.append('release')), patch.object(app.subprocess, 'Popen', side_effect=launch):
            self.jobs.run('video')
        self.assertEqual(order, ['release', 'asr'])
        self.assertEqual(self.jobs.snapshot()['status'], 'complete')

    def test_jobs_reuse_session_and_model_controls_complete(self):
        self.jobs.reserve('load', kind='tts_model')
        with patch.object(self.jobs.session, 'load') as load:
            self.jobs.run('qwen3')
            load.assert_called_once()
            self.assertEqual(load.call_args.args[0], 'qwen3')
        self.assertEqual(self.jobs.snapshot()['status'], 'complete')
        self.jobs.reserve('release', kind='tts_unload')
        with patch.object(self.jobs.session, 'unload') as unload:
            self.jobs.run('')
            unload.assert_called_once()
        self.assertEqual(self.jobs.snapshot()['status'], 'complete')
        self.jobs.reserve('speech', kind='tts')
        with patch.object(self.jobs.session, 'generate', side_effect=RuntimeError('worker stopped')):
            self.jobs.run('request.json')
        self.assertEqual(self.jobs.snapshot()['status'], 'error')
        self.assertEqual(self.jobs.snapshot()['message'], 'worker stopped')

    def test_voice_design_settings_reach_worker_and_audio_metadata(self):
        settings = {'preset':'Custom','instruction':'A warm male voice. Speak clearly and softly.'}
        request = self.root / 'app' / '.state' / 'voice-test' / 'request.json'
        tts_library.write_json(request, {'model':'qwen3_design','texts':['Only this sentence is spoken.'], 'voice_design':settings})
        def worker(command, **options):
            self.assertTrue(command[3].endswith('tts_worker.py'))
            voice_path = Path(command[command.index('--voice-settings') + 1])
            self.assertEqual(json.loads(voice_path.read_text(encoding='utf-8')), settings)
            self.assertEqual(options['stdin'].read(), 'Only this sentence is spoken.\n/exit\n')
            output = Path(command[-1]) / '01 - VoiceDesign.wav'
            with wave.open(str(output), 'wb') as audio:
                audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(24000)
                audio.writeframes(b'\0\0' * 2400)
            process = MagicMock(); process.__enter__.return_value = process
            process.stdout = io.StringIO('Saved: ' + str(output) + '\n'); process.wait.return_value = 0
            return process
        projects = self.root / 'app' / 'Projects' / 'tts'
        with patch.object(tts_workflow.subprocess, 'Popen', side_effect=worker):
            tts_workflow.generate(request, projects=projects)
        group = tts_library.days(projects)[0]
        metadata = tts_library.entries(projects, group['date'])[0]
        self.assertEqual(metadata['voice_design'], settings)
        self.assertEqual(metadata['text'], 'Only this sentence is spoken.')

    def test_reference_voice_upload_lists_voice_and_validates_generation_selection(self):
        voices = self.root / 'voices'
        recording = io.BytesIO()
        with wave.open(recording, 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(bytes(32000))

        with patch.object(tts_library, 'REFERENCE_ROOT', voices):
            self.assertEqual(json.loads(self.request('/api/tts/reference-voices')[2]), [])
            self.assertEqual(self.request('/api/tts/reference-voices?name=Bad', b'not a WAV')[0], 400)
            status, _, body = self.request('/api/tts/reference-voices?name=Practice%20voice&transcript=Hello',
                                           recording.getvalue())
            self.assertEqual(status, 201)
            voice = json.loads(body)
            self.assertEqual(voice['name'], 'Practice voice')
            self.assertEqual(json.loads(self.request('/api/tts/reference-voices')[2]), [voice])
            stored = tts_library.read_reference_voice(voice['id'])
            self.assertEqual(stored['transcript'], 'Hello')
            self.assertEqual(stored['audio'].read_bytes(), recording.getvalue())
            for model in ('chatterbox', 'qwen3'):
                payload = {'model': model, 'text': 'One sentence.', 'reference_voice': voice['id']}
                self.assertEqual(tts_library.validate_request(payload)['reference_voice'], voice['id'])
            payload['reference_voice'] = '../outside'
            self.assertEqual(self.request('/api/create/tts', json.dumps(payload).encode())[0], 400)

    def test_worker_overrides_voice_in_memory_without_changing_shared_files(self):
        source = self.root / 'tts-source'
        source.mkdir()
        script = source / 'shadowing.py'
        original = "def load_voice_design_settings():\n    return {'preset':'original','instruction':'unchanged'}\n"
        script.write_text(original, encoding='utf-8')
        shared = source / 'QwenTTS' / 'voice_design.json'
        tts_library.write_json(shared, {'preset':'Natural','instruction':'existing shared voice'})
        before = shared.read_bytes()
        settings = {'preset':'Custom','instruction':'A lively, clear voice.'}
        snapshot = self.root / 'snapshot.json'
        tts_library.write_json(snapshot, settings)
        with patch.object(tts_worker, 'SHADOWING_SCRIPT', script):
            loaded = tts_worker.load_shadowing(snapshot)
            self.assertEqual(loaded.load_voice_design_settings(), settings)
        self.assertEqual(shared.read_bytes(), before)
        self.assertEqual(script.read_text(encoding='utf-8'), original)


if __name__ == '__main__':
    unittest.main()
