"""A recording uploaded together with its Teams transcript (.vtt).

The project page reads the .vtt in the browser (static/js/studio/teams-transcript.js)
and sends its segments with the video or audio file. The upload goes through
Speakr's own ingestion; ``prepare`` stores the segments in
``studio_upload_transcript`` with the new recording, in the same commit.

When the recording's transcription job starts, ``transcript_connector`` hands it
a stand-in transcriber that answers with those segments instead of sending the
audio to the speech-to-text service (one marked line in
src/tasks/processing.py). Everything after that is Speakr's usual path: the
title, ONE summary, the status. So a Teams meeting is transcribed and
summarised once, with real speaker names, and nothing waits on Whisper.
"""

import json
import math

from src.database import db
from src.services.transcription.base import (BaseTranscriptionConnector, ConnectorSpecifications,
                                             TranscriptionCapability, TranscriptionResponse,
                                             TranscriptionSegment)

MAX_BYTES = 20 * 1024 * 1024
MAX_SEGMENTS = 100_000
MAX_SPEAKER = 200
MAX_SENTENCE = 20_000


class TranscriptError(ValueError):
    pass


def read_segments(upload):
    """The segments of the ``teams_transcript`` part (a file, or a text field) as stored JSON;
    TranscriptError when unusable."""
    raw = upload.encode() if isinstance(upload, str) else upload.read(MAX_BYTES + 1) if upload else b''
    if not raw or len(raw) > MAX_BYTES:
        raise TranscriptError('size')
    try:
        items = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise TranscriptError('json')
    return json.dumps(clean_segments(items))


def _seconds(value, required):
    if value is None and not required:
        return True
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def clean_segments(items, times_required=True):
    """A list of {speaker, sentence, start_time, end_time} as it is stored; TranscriptError when unusable.

    A line without text is left out. times_required=False is for a transcript
    a person corrected: a line may have no times (None), no speaker, and a
    name is kept whole, for Speakr's own rule on long names to refuse.
    """
    if not isinstance(items, list) or not items or len(items) > MAX_SEGMENTS:
        raise TranscriptError('shape')
    clean = []
    for item in items:
        if not isinstance(item, dict):
            raise TranscriptError('shape')
        speaker, sentence = item.get('speaker'), item.get('sentence')
        start, end = item.get('start_time'), item.get('end_time')
        if speaker is None and not times_required:
            speaker = ''
        if not isinstance(speaker, str) or not isinstance(sentence, str):
            raise TranscriptError('shape')
        if not _seconds(start, times_required) or not _seconds(end, times_required):
            raise TranscriptError('shape')
        speaker, sentence = speaker.strip(), sentence.strip()
        if times_required:
            speaker, sentence = speaker[:MAX_SPEAKER] or 'Unknown', sentence[:MAX_SENTENCE]
        elif len(sentence) > MAX_SENTENCE:
            raise TranscriptError('shape')
        if start is not None and end is not None:
            end = max(start, end)
        if sentence:
            clean.append({'speaker': speaker, 'sentence': sentence,
                          'start_time': None if start is None else float(start),
                          'end_time': None if end is None else float(end)})
    if not clean:
        raise TranscriptError('shape')
    return clean


def keep_with(segments_json):
    """``prepare`` for ingest: the transcript row goes in with the recording."""
    from src.studio.models import StudioUploadTranscript

    def prepare(recording):
        db.session.add(StudioUploadTranscript(recording_id=recording.id, segments=segments_json))
    return prepare


class _StoredAsSent(TranscriptionResponse):
    """Stored exactly as Teams named the speakers (no SPEAKER_NN renumbering of names with digits)."""

    def to_storage_format(self):
        return json.dumps([{'speaker': s.speaker, 'sentence': s.text, 'start_time': s.start_time,
                            'end_time': s.end_time} for s in self.segments])


class TeamsTranscriptConnector(BaseTranscriptionConnector):
    """Answers a transcription request with the Teams transcript sent with the upload."""

    PROVIDER_NAME = 'teams_transcript'
    CAPABILITIES = {TranscriptionCapability.DIARIZATION}
    # The audio is never sent anywhere, so nothing is chunked or re-encoded for a service.
    SPECIFICATIONS = ConnectorSpecifications(handles_chunking_internally=True)
    default_diarize = True
    model = 'teams-transcript'

    def __init__(self, recording_id):
        self.recording_id = recording_id
        super().__init__({})

    def _validate_config(self):
        pass

    def transcribe(self, request):
        from src.studio.models import StudioUploadTranscript
        row = db.session.get(StudioUploadTranscript, self.recording_id)
        if row is None:
            raise RuntimeError('The Teams transcript sent with this recording is gone')
        items = json.loads(row.segments)
        # Used once: gone with the job's own commit of the transcript, so a
        # later "reprocess transcription" goes to the speech-to-text service.
        db.session.delete(row)
        segments = [TranscriptionSegment(text=i['sentence'], speaker=i['speaker'], start_time=i['start_time'],
                                         end_time=i['end_time']) for i in items]
        return _StoredAsSent(text='\n'.join(f"[{s.speaker}]: {s.text}" for s in segments), segments=segments,
                             speakers=list(dict.fromkeys(s.speaker for s in segments)),
                             provider=self.PROVIDER_NAME, model=self.model)


def transcript_connector(recording_id):
    """The stand-in transcriber when a Teams transcript came with this recording, else None."""
    from src.studio.models import StudioUploadTranscript
    if db.session.get(StudioUploadTranscript, recording_id) is None:
        return None
    return TeamsTranscriptConnector(recording_id)
