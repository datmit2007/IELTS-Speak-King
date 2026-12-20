import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from speakers import Paragraphs


def word(text, start):
    return dict(text=text, start_ms=start, end_ms=start + 100)


class SpeakerTests(unittest.TestCase):
    def test_returning_speaker_across_chunks(self):
        p = Paragraphs([(0, 200, 7), (200, 400, 2), (400, 800, 7)])
        p.add('Hello, there! Yes', [word('Hello', 0), word('Yes', 210)])
        p.add('Really?', [word('Really', 410)])
        self.assertEqual(p.render(), 'Speaker 1: [00:00] Hello, there!\n\nSpeaker 2: Yes\n\nSpeaker 1: Really?')

    def test_overlap_and_silence_do_not_force_breaks(self):
        p = Paragraphs([(0, 200, 0), (100, 300, 1)])
        p.add('A B C D', [word(c, i * 100) for i, c in enumerate('ABCD')])
        self.assertEqual(p.render(), 'Speaker 1: [00:00] A B\n\nSpeaker 2: C D')

    def test_without_pack_keep_existing_format(self):
        p = Paragraphs([])
        for text in ('One', 'sentence.', 'Next.'):
            p.add(text, [])
        self.assertEqual(p.render(), '[00:00] One sentence.\n\nNext.')

    def test_short_word_just_before_next_turn(self):
        p = Paragraphs([(0, 100, 0), (500, 800, 1)])
        p.add('Hello Oh yes', [word('Hello', 0), word('Oh', 390), word('yes', 520)])
        self.assertEqual(p.render(), 'Speaker 1: [00:00] Hello\n\nSpeaker 2: Oh yes')
        p.add('Indeed.', [word('Indeed', 640)])
        self.assertEqual(p.render(), 'Speaker 1: [00:00] Hello\n\nSpeaker 2: Oh yes Indeed.')

    def test_single_speaker_label_only_at_start(self):
        p = Paragraphs([(0, 500, 4)])
        p.add('First paragraph.', [])
        p.add('Second paragraph.', [])
        self.assertEqual(p.render(), 'Speaker 1: [00:00] First paragraph.\n\nSecond paragraph.')

    def test_time_marker_inside_a_turn_and_at_a_speaker_change(self):
        p = Paragraphs([(0, 60_000, 7), (60_000, 61_000, 2), (61_000, 62_000, 7)])
        p.add('One more', [word('One', 29_900), word('more', 30_000)])
        p.add('time. Yes. Okay.', [word('time.', 59_900), word('Yes.', 60_000), word('Okay.', 61_000)])
        self.assertEqual(p.render(), 'Speaker 1: [00:00] One [00:30] more time.\n\n'
                                    'Speaker 2: [01:00] Yes.\n\nSpeaker 1: Okay.')

    def test_timestamps_without_speaker_pack_skip_empty_intervals(self):
        p = Paragraphs([])
        p.add('Hello, there.', [word('Hello,', 0), word('there.', 100)])
        p.add('Still here.', [word('Still', 90_100), word('here.', 90_230)])
        self.assertEqual(p.render(), '[00:00] Hello, there.\n\n[01:30] Still here.')
