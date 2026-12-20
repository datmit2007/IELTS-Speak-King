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
        self.assertEqual(p.render(), 'Speaker 1: Hello, there!\n\nSpeaker 2: Yes\n\nSpeaker 1: Really?')

    def test_overlap_and_silence_do_not_force_breaks(self):
        p = Paragraphs([(0, 200, 0), (100, 300, 1)])
        p.add('A B C D', [word(c, i * 100) for i, c in enumerate('ABCD')])
        self.assertEqual(p.render(), 'Speaker 1: A B\n\nSpeaker 2: C D')

    def test_without_pack_keep_existing_format(self):
        p = Paragraphs([])
        for text in ('One', 'sentence.', 'Next.'):
            p.add(text, [])
        self.assertEqual(p.render(), 'One sentence.\n\nNext.')

    def test_short_word_just_before_next_turn(self):
        p = Paragraphs([(0, 100, 0), (500, 800, 1)])
        p.add('Hello Oh yes', [word('Hello', 0), word('Oh', 390), word('yes', 520)])
        self.assertEqual(p.render(), 'Speaker 1: Hello\n\nSpeaker 2: Oh yes')
        p.add('Indeed.', [word('Indeed', 640)])
        self.assertEqual(p.render(), 'Speaker 1: Hello\n\nSpeaker 2: Oh yes Indeed.')

    def test_single_speaker_label_only_at_start(self):
        p = Paragraphs([(0, 500, 4)])
        p.add('First paragraph.', [])
        p.add('Second paragraph.', [])
        self.assertEqual(p.render(), 'Speaker 1: First paragraph.\n\nSecond paragraph.')
