"""Private Lambda entry point for bounded speech transcription."""
from base64 import b64decode
from binascii import Error
import logging

from Audio.transcribe import AudioError, MAX_UPLOAD, transcribe_audio


def handler(event, context):
    logging.getLogger("Audio").setLevel(logging.INFO)
    try:
        encoded = event.get("audio")
        if not isinstance(encoded, str) or len(encoded) > (MAX_UPLOAD + 2) // 3 * 4:
            raise AudioError("audio_size_invalid")
        return {"result": transcribe_audio(b64decode(encoded, validate=True))}
    except Error:
        return {"error": "invalid_audio"}
    except AudioError as error:
        return {"error": str(error)}
