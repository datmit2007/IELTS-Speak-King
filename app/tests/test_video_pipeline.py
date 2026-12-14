import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import workflow


class VideoPipelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / 'source.webm'
        self.wave = self.folder / 'audio.wav'
        self.worker = MagicMock()
        self.worker.poll.return_value = None

    def plan(self, codecs, *, importing=False, mac=True):
        probe = '  Stream #0:0: Video: av1 (Main), yuv420p(tv)\n  Stream #0:1: Audio: opus, 48000 Hz'
        with patch.object(workflow, 'MACOS', mac), patch.object(workflow, 'find_ffmpeg', return_value='ffmpeg'), \
                patch.object(workflow, 'run_tool', return_value=MagicMock(stderr=probe)), \
                patch.object(workflow, 'run_ffmpeg') as run:
            result = workflow.convert(self.source, self.folder, self.wave, importing=importing, webm_codecs=codecs)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[1], 'Extracting audio')
            self.assertIn(str(self.source), run.call_args.args[0])
            return result

    def test_mac_webm_requires_matching_pair_and_windows_keeps_existing_support(self):
        for mac, codecs in ((True, ['av1-opus']), (False, [])):
            self.assertEqual(self.plan(codecs, importing=True, mac=mac), (self.folder / 'video.webm', None))
        media, task = self.plan(['av1-opus'])
        with patch.object(workflow, 'run_ffmpeg') as run:
            task(Event())
        self.assertEqual(media.name, 'video.webm')
        self.assertIn('copy', run.call_args.args[0])

    def test_mac_hardware_failure_discards_partial_and_retries_software(self):
        media, task = self.plan(['vp9-opus'])
        self.assertEqual(media.name, 'video.mp4')
        def encode(command, *args, **kwargs):
            if 'h264_videotoolbox' in command:
                media.write_bytes(b'partial')
                raise subprocess.CalledProcessError(1, command)
            self.assertFalse(media.exists())
            self.assertIn('libx264', command)

        with patch.object(workflow, 'MACOS', True), patch.object(workflow, 'run_ffmpeg', side_effect=encode) as run:
            task(Event())
        self.assertEqual(run.call_count, 2)

    def test_parallel_video_and_recognition_finish_before_return(self):
        started, recognizing, finished = Event(), Event(), Event()
        def encode(cancel):
            started.set()
            self.assertTrue(recognizing.wait(3))
            finished.set()

        def recognize(*args):
            recognizing.set()
            self.assertTrue(started.wait(3))
            return [workflow.Word('test', 0, 200)], 200

        with patch.object(workflow, 'transcribe', side_effect=recognize):
            workflow.transcribe_with_video(encode, self.wave, self.worker, 'en', 'nano')
        self.assertTrue(finished.is_set())

    def test_recognition_failure_cancels_conversion(self):
        def encode(cancel):
            self.assertTrue(cancel.wait(3))

        with patch.object(workflow, 'transcribe', side_effect=ValueError('ASR failed')):
            with self.assertRaisesRegex(ValueError, 'ASR failed'):
                workflow.transcribe_with_video(encode, self.wave, self.worker, 'en', 'full')

    def test_video_failure_preserves_original_and_stops_model(self):
        self.source.write_bytes(b'original')
        projects = self.folder / 'projects'
        stopped = Event()
        self.worker.terminate.side_effect = stopped.set
        task = MagicMock(side_effect=OSError('conversion failed'))

        def recognize(*args):
            self.assertTrue(stopped.wait(3))
            raise RuntimeError('worker exited')

        with patch.object(workflow, 'convert', return_value=(self.folder / 'video.mp4', task)), \
                patch.object(workflow, 'transcribe', side_effect=recognize):
            with self.assertRaisesRegex(OSError, 'conversion failed'):
                workflow.prepare(self.source, projects, open_page=False, primary=self.worker)
        self.worker.terminate.assert_called_once()
        self.assertEqual(self.source.read_bytes(), b'original')
        self.assertEqual(list(projects.iterdir()), [])
