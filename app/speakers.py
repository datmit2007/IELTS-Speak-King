"""Speaker turns and timestamps for Text only. All speech text comes from Cohere."""
import sys


MARKER_INTERVAL_MS = 30_000


def timestamp_label(bucket):
    minutes, seconds = divmod(bucket * MARKER_INTERVAL_MS // 1000, 60)
    hours, minutes = divmod(minutes, 60)
    return f'[{hours:02}:{minutes:02}:{seconds:02}]' if hours else f'[{minutes:02}:{seconds:02}]'


def speaker_turns(wave, root, speaker_count=None):
    import soundfile as sf

    sys.path.insert(0, str(root / 'lib'))
    try:
        import sherpa_onnx as s
    finally:
        sys.path.pop(0)

    config = s.OfflineSpeakerDiarizationConfig(
        segmentation=s.OfflineSpeakerSegmentationModelConfig(
            pyannote=s.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(root / 'model.onnx')),
            num_threads=2),
        embedding=s.SpeakerEmbeddingExtractorConfig(model=str(root / 'titanet.onnx'), num_threads=2),
        clustering=s.FastClusteringConfig(num_clusters=speaker_count or -1, threshold=0.75),
        min_duration_on=0.1, min_duration_off=0.3)
    if not config.validate():
        raise ValueError('Invalid speaker models')
    detector = s.OfflineSpeakerDiarization(config)
    samples, rate = sf.read(wave, dtype='float32')
    if rate != detector.sample_rate or samples.ndim != 1:
        raise ValueError('Expected mono audio at 16 kHz')
    result = detector.process(samples)
    return [(round(t.start * 1000), round(t.end * 1000), t.speaker)
            for t in result.sort_by_start_time()]


class Paragraphs:
    def __init__(self, turns):
        speakers = {speaker for _, _, speaker in turns}
        self.turns = iter(turns)
        self.pending = next(self.turns, None)
        self.active = []
        self.previous = None
        self.last = next(iter(speakers)) if len(speakers) == 1 else None
        self.multiple_speakers = len(speakers) > 1
        self.blocks = []
        self.last_bucket = -1

    def speaker(self, start, end):
        while self.pending and self.pending[0] < end:
            self.active.append(self.pending)
            self.pending = next(self.turns, None)
        for turn in self.active:
            if turn[1] <= start and (self.previous is None or turn[1] > self.previous[1]):
                self.previous = turn
        self.active = [t for t in self.active if t[1] > start]
        if not self.active:
            # Short words can fall outside the speech detector's boundaries.
            if self.pending and (not self.previous or self.pending[0] - end < start - self.previous[1]):
                return self.pending[2]
            return self.last
        # Prefer continuity when two speakers overlap equally.
        return max(self.active, key=lambda t: (min(end, t[1]) - max(start, t[0]), t[2] == self.last))[2]

    def add(self, text, words, *, start_ms=0):
        # Slice the original transcript so punctuation and unaligned words survive.
        cuts = [(0, self.last)]
        markers = []
        cursor = 0
        for word in words:
            pos = text.find(word['text'], cursor)
            if pos < 0:
                continue
            cursor = pos + len(word['text'])
            bucket = word['start_ms'] // MARKER_INTERVAL_MS
            if bucket > self.last_bucket:
                markers.append((pos, bucket))
                self.last_bucket = bucket
            speaker = self.speaker(word['start_ms'], word['end_ms'])
            if self.last is None:
                cuts[0] = (0, speaker)
            elif speaker != self.last:
                cuts.append((pos, speaker))
            self.last = speaker
        if self.last_bucket < 0 and text.strip():
            # If the first chunk has no aligned words, its start is still known.
            self.last_bucket = start_ms // MARKER_INTERVAL_MS
            markers.append((len(text) - len(text.lstrip()), self.last_bucket))
        for (left, speaker), (right, _) in zip(cuts, cuts[1:] + [(len(text), None)]):
            raw = text[left:right]
            part = raw.strip()
            if not part:
                continue
            start = left + len(raw) - len(raw.lstrip())
            part_markers = [(pos - start, bucket) for pos, bucket in markers if start <= pos < right]
            if self.blocks:
                previous_speaker, previous_text, previous_markers = self.blocks[-1]
                # Don't leave a short reply split by an arbitrary ASR chunk boundary.
                join_short = self.multiple_speakers and speaker is not None and len(previous_text.split()) < 5
                if speaker == previous_speaker and (join_short or not previous_text.endswith(('.', '!', '?', '…'))):
                    offset = len(previous_text) + 1
                    previous_markers.extend((offset + pos, bucket) for pos, bucket in part_markers)
                    self.blocks[-1] = (speaker, previous_text + ' ' + part, previous_markers)
                    continue
            self.blocks.append((speaker, part, part_markers))

    def render(self):
        labels = {}
        paragraphs = []
        previous_speaker = None
        for speaker, text, markers in self.blocks:
            for pos, bucket in reversed(markers):
                space = ' ' if pos and not text[pos - 1].isspace() else ''
                text = text[:pos] + space + timestamp_label(bucket) + ' ' + text[pos:]
            if speaker is not None and speaker != previous_speaker:
                number = labels.setdefault(speaker, len(labels) + 1)
                text = f'Speaker {number}: {text}'
            paragraphs.append(text)
            previous_speaker = speaker
        return '\n\n'.join(paragraphs)
