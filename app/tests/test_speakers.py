import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from speakers import Paragraphs


def word(text, start):
    return dict(text=text, start_ms=start, end_ms=start + 100)


class SpeakerTests(unittest.TestCase):
    def test_returning_speaker_across_chunks(self):
        p = Paragraphs([(0, 200, 0), (200, 400, 1), (400, 800, 0)])
        p.add('Hello, there! Yes', [word('Hello', 0), word('Yes', 210)])
        p.add('Really?', [word('Really', 410)])
        self.assertEqual(p.blocks, ['Hello, there!', 'Yes', 'Really?'])

    def test_overlap_and_silence_do_not_force_breaks(self):
        p = Paragraphs([(0, 200, 0), (100, 300, 1)])
        p.add('A B C D', [word(c, i * 100) for i, c in enumerate('ABCD')])
        self.assertEqual(p.blocks, ['A B', 'C D'])

    def test_without_pack_keep_existing_format(self):
        p = Paragraphs([])
        for text in ('One', 'sentence.', 'Next.'):
            p.add(text, [])
        self.assertEqual(p.blocks, ['One sentence.', 'Next.'])

    def test_short_word_just_before_next_turn(self):
        p = Paragraphs([(0, 100, 0), (500, 800, 1)])
        p.add('Hello Oh yes', [word('Hello', 0), word('Oh', 390), word('yes', 520)])
        self.assertEqual(p.blocks, ['Hello', 'Oh yes'])
        p.add('Indeed.', [word('Indeed', 640)])
        self.assertEqual(p.blocks, ['Hello', 'Oh yes Indeed.'])
