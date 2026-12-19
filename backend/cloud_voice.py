"""Invoke the project-private transcription worker without storing recordings."""
from base64 import b64encode
from functools import lru_cache
import json
from os import environ

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException


@lru_cache(maxsize=1)
def worker_client():
    return boto3.client("lambda", region_name=environ.get("AWS_REGION", "ap-southeast-2"),
                        config=Config(connect_timeout=2, read_timeout=23, retries={"total_max_attempts": 1}))


def transcribe(payload):
    name = environ.get("CLEARSLOT_TRANSCRIPTION_FUNCTION")
    if not name:
        raise HTTPException(503, "transcription_worker_unavailable")
    try:
        response = worker_client().invoke(FunctionName=name, InvocationType="RequestResponse",
                                          Payload=json.dumps({"audio": b64encode(payload).decode("ascii")}).encode())
        with response["Payload"] as stream:
            result = json.load(stream)
    except (BotoCoreError, ClientError, ValueError) as error:
        raise HTTPException(504 if "Timeout" in type(error).__name__ else 503,
                            "transcription_worker_unavailable") from None
    if response.get("FunctionError") or not isinstance(result, dict):
        raise HTTPException(503, "transcription_worker_unavailable")
    if "result" in result:
        return result["result"]
    error = result.get("error")
    if error == "transcription_busy":
        raise HTTPException(429, error)
    if error in {"invalid_audio", "unsupported_audio", "audio_too_long", "empty_audio", "audio_size_invalid"}:
        raise HTTPException(422, error)
    raise HTTPException(503, "transcription_worker_unavailable")
