from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import wave

from fastapi import HTTPException

from Audio.transcribe import AudioError, MAX_UPLOAD, decode, transcribe_audio
from Audio.worker import handler
from backend.cloud_voice import transcribe as invoke_cloud_voice

try:
    import av
except ImportError:
    av = None


class VoiceTests(unittest.TestCase):
    def test_rejects_empty_and_large_uploads_before_decode(self):
        for blob in (b"", bytes(MAX_UPLOAD + 1)):
            with self.assertRaisesRegex(AudioError, "audio_size_invalid"):
                transcribe_audio(blob)

    def test_private_worker_decodes_only_its_audio_envelope(self):
        self.assertEqual(handler({"audio": "!!"}, None), {"error": "invalid_audio"})
        with patch("Audio.worker.transcribe_audio", return_value={"transcript": "training fixture"}) as voice:
            self.assertEqual(handler({"audio": b64encode(b"sound").decode()}, None),
                             {"result": {"transcript": "training fixture"}})
            voice.assert_called_once_with(b"sound")

    def test_aws_transcription_forwards_worker_status(self):
        with patch.dict("os.environ", {"CLEARSLOT_TRANSCRIPTION_FUNCTION": "test-voice"}):
            with patch("backend.cloud_voice.worker_client") as client:
                invoke = client.return_value.invoke
                invoke.return_value = {"Payload": BytesIO(b'{"result":{"transcript":"example"}}')}
                self.assertEqual(invoke_cloud_voice(b"sample"), {"transcript": "example"})
                self.assertEqual(json.loads(invoke.call_args.kwargs["Payload"]), {"audio": "c2FtcGxl"})
                invoke.return_value = {"Payload": BytesIO(b'{"error":"audio_too_long"}')}
                with self.assertRaises(HTTPException) as failure:
                    invoke_cloud_voice(b"sample")
                self.assertEqual(failure.exception.status_code, 422)

    @unittest.skipUnless(av, "optional audio dependencies are not installed")
    def test_fixture_format_and_duration(self):
        audio = Path("Audio/test/sample.wav").read_bytes()
        waveform, duration = decode(audio, 30)
        self.assertGreater(len(waveform), 0)
        self.assertAlmostEqual(duration, 2.54, places=1)
        with self.assertRaisesRegex(AudioError, "audio_too_long"):
            decode(audio, 1)

    @unittest.skipUnless(av, "optional audio dependencies are not installed")
    def test_silent_wav_and_corrupt_upload(self):
        target = BytesIO()
        with wave.open(target, "wb") as wav:
            wav.setparams((1, 2, 16000, 16000, "NONE", "not compressed"))
            wav.writeframes(bytes(32000))
        with patch("Audio.transcribe.model") as init:
            self.assertEqual(transcribe_audio(target.getvalue())["transcription_status"], "no_speech")
            init.assert_not_called()
        with self.assertRaisesRegex(AudioError, "invalid_audio"):
            decode(b"invalid recording", 30)
