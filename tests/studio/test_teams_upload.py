"""A recording uploaded with its Teams transcript: transcribed from the .vtt, summarised once."""

import io
import json
import time
from unittest.mock import MagicMock, patch

import pytest

import src.tasks.processing as proc
from src.app import app, db
from src.models import ProcessingJob, Recording
from src.studio import teams_upload
from src.studio.models import StudioProject, StudioUploadTranscript
from tests.studio.support import world  # noqa: F401

SEGMENTS = [
    {'speaker': 'Rowan', 'sentence': 'Morning, everyone.', 'start_time': 3.12, 'end_time': 5.4},
    {'speaker': 'Room 3', 'sentence': 'Can you hear us?', 'start_time': 6.0, 'end_time': 7.5},
    {'speaker': 'Rowan', 'sentence': 'Yes.', 'start_time': 8, 'end_time': 8.5},
]


def _part(payload):
    return io.BytesIO(json.dumps(payload).encode() if not isinstance(payload, bytes) else payload)


def test_segments_are_checked_and_cleaned():
    stored = json.loads(teams_upload.read_segments(_part(SEGMENTS + [
        {'speaker': '  ', 'sentence': ' Hello ', 'start_time': 9, 'end_time': 8},
        {'speaker': 'Kane', 'sentence': '   ', 'start_time': 10, 'end_time': 11}])))
    assert [s['speaker'] for s in stored] == ['Rowan', 'Room 3', 'Rowan', 'Unknown']
    assert stored[3] == {'speaker': 'Unknown', 'sentence': 'Hello', 'start_time': 9.0, 'end_time': 9.0}
    for bad in (b'', b'not json', {}, [], ['x'], [{'speaker': 1, 'sentence': 'a', 'start_time': 0, 'end_time': 1}],
                [{'speaker': 'a', 'sentence': 'a', 'start_time': -1, 'end_time': 1}],
                [{'speaker': 'a', 'sentence': 'a', 'start_time': True, 'end_time': 1}],
                [{'speaker': 'a', 'sentence': ' ', 'start_time': 0, 'end_time': 1}]):
        with pytest.raises(teams_upload.TranscriptError):
            teams_upload.read_segments(_part(bad))
    with pytest.raises(teams_upload.TranscriptError):
        teams_upload.read_segments(None)


def _convert(filepath, **kwargs):
    result = MagicMock()
    result.output_path = filepath
    result.was_converted = result.was_compressed = False
    return result


def _upload(client, project_id, transcript):
    data = {'file': (io.BytesIO(b'RIFF' + b'\x00' * 2048), 'Meeting.mp3')}
    if transcript is not None:
        data['teams_transcript'] = (_part(transcript), 'transcript.json')
    with patch('src.services.recording_ingestion.get_codec_info',
               return_value={'has_video': False, 'audio_codec': 'mp3', 'duration': 60.0}), \
         patch('src.services.recording_ingestion.convert_if_needed', side_effect=_convert), \
         patch('src.services.recording_ingestion.get_duration', return_value=60.0), \
         patch('src.services.recording_ingestion.get_creation_date', return_value=None), \
         patch('src.services.webhook_dispatch.emit_webhook_event'):
        return client.post(f'/api/studio/projects/{project_id}/recordings', data=data,
                           content_type='multipart/form-data')


def _drop_files(owner_id):
    from src.services.storage import get_storage_service
    storage = get_storage_service()
    for rec in Recording.query.filter_by(user_id=owner_id).all():
        storage.delete(rec.audio_path, missing_ok=True)


def test_the_upload_keeps_the_transcript_with_the_recording_in_the_project(world):
    owner = world.user()
    project_id = world.project(owner)
    try:
        response = _upload(world.client(owner), project_id, SEGMENTS)
        assert response.status_code == 202, response.get_data(as_text=True)
        db.session.expire_all()
        recording = db.session.get(Recording, response.get_json()['id'])
        assert recording.folder_id == db.session.get(StudioProject, project_id).folder_id
        row = db.session.get(StudioUploadTranscript, recording.id)
        assert [s['speaker'] for s in json.loads(row.segments)] == ['Rowan', 'Room 3', 'Rowan']
        assert ProcessingJob.query.filter_by(recording_id=recording.id, job_type='transcribe').count() == 1
    finally:
        _drop_files(owner)


def test_an_unreadable_transcript_stops_the_upload(world):
    owner = world.user()
    project_id = world.project(owner)
    for transcript in (b'nope', []):  # none at all is an upload for speech-to-text (test_engine_uploads.py)
        response = _upload(world.client(owner), project_id, transcript)
        assert response.status_code == 400
    assert Recording.query.filter_by(user_id=owner).count() == 0


def test_someone_without_the_project_gets_404(world):
    owner, stranger = world.user(), world.user()
    project_id = world.project(owner)
    assert _upload(world.client(stranger), project_id, SEGMENTS).status_code == 404


def _transcribe(recording_id, path, speech_to_text):
    with patch('src.services.transcription.get_connector', return_value=speech_to_text), \
         patch.object(proc, 'is_video_file', return_value=False), \
         patch.object(proc, 'convert_if_needed', return_value=MagicMock(was_converted=False)), \
         patch.object(proc, 'ENABLE_INQUIRE_MODE', False), \
         patch.object(proc, 'generate_title_task') as title, \
         patch.object(proc, 'chunking_service') as chunker:
        chunker.needs_chunking.return_value = False
        chunker.get_audio_duration.return_value = 60.0
        proc.transcribe_with_connector(app.app_context(), recording_id, path, 'Meeting.mp3', time.time(),
                                       mime_type='audio/mpeg')
    return title


def test_the_job_uses_the_teams_transcript_once_and_summarises_once(world, tmp_path):
    import os
    owner = world.user()
    recording_id = world.recording(owner, status='PENDING')
    db.session.add(StudioUploadTranscript(recording_id=recording_id, segments=teams_upload.read_segments(
        _part(SEGMENTS))))
    db.session.commit()
    path = os.path.join(app.config['UPLOAD_FOLDER'], f'teams_{recording_id}.mp3')
    with open(path, 'wb') as handle:
        handle.write(b'\x00' * 1024)
    speech_to_text = MagicMock()
    try:
        title = _transcribe(recording_id, path, speech_to_text)
    finally:
        os.remove(path)
        # The job records the minutes as usage; that row would keep the test's user (PostgreSQL).
        from src.models import TranscriptionUsage
        db.session.rollback()
        summaries = ProcessingJob.query.filter_by(recording_id=recording_id, job_type='summarize').count()
        TranscriptionUsage.query.filter_by(user_id=owner).delete(synchronize_session=False)
        db.session.commit()
    speech_to_text.transcribe.assert_not_called()
    # The title in this job, the summary as a job of its own.
    assert title.call_count == 1 and title.call_args.kwargs['will_auto_summarize'] is True
    assert summaries == 1
    db.session.expire_all()
    stored = json.loads(db.session.get(Recording, recording_id).transcription)
    # Names as Teams wrote them, digits too (no SPEAKER_NN).
    assert [(s['speaker'], s['sentence']) for s in stored] == [
        ('Rowan', 'Morning, everyone.'), ('Room 3', 'Can you hear us?'), ('Rowan', 'Yes.')]
    assert db.session.get(StudioUploadTranscript, recording_id) is None
    assert teams_upload.transcript_connector(recording_id) is None


def test_deleting_the_recording_takes_its_unused_transcript(world):
    owner = world.user()
    recording_id = world.recording(owner, status='PENDING')
    db.session.add(StudioUploadTranscript(recording_id=recording_id, segments='[]'))
    db.session.commit()
    db.session.delete(db.session.get(Recording, recording_id))
    db.session.commit()
    assert db.session.get(StudioUploadTranscript, recording_id) is None
