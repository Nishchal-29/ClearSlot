"""Bounded, in-memory CPU INT8 transcription."""
from functools import lru_cache
from io import BytesIO
import logging
from os import environ
from threading import Lock
from time import perf_counter

MAX_UPLOAD = 1_000_000
RATE = 16_000
FORMATS = {"wav", "mp3", "webm", "mp4", "ogg"}
SLOT = Lock()
LOGGER = logging.getLogger(__name__)


class AudioError(ValueError):
    pass


class Transcriber:
    def __init__(self, model_size="small", model_directory=None):
        started = perf_counter()
        from faster_whisper import WhisperModel

        threads = min(4, max(1, int(environ.get("CLEARSLOT_WHISPER_THREADS", "4"))))
        self.beam_size = min(5, max(1, int(environ.get("CLEARSLOT_WHISPER_BEAM_SIZE", "3"))))
        self.model = WhisperModel(model_directory or model_size, device="cpu", compute_type="int8", cpu_threads=threads,
                                  local_files_only=True)
        LOGGER.info("Whisper model %s initialized in %.2f seconds", model_size, perf_counter() - started)

    def transcribe(self, audio):
        segments, info = self.model.transcribe(audio, task="transcribe", beam_size=self.beam_size, vad_filter=True)
        transcript = " ".join(segment.text.strip() for segment in segments).strip()
        return transcript, info.language if transcript else None


@lru_cache(maxsize=1)
def model(model_size, model_directory):
    return Transcriber(model_size, model_directory)


def decode(payload, limit):
    import av
    import numpy as np

    try:
        with av.open(BytesIO(payload), options={"protocol_whitelist": "pipe"}) as container:
            if not (set(container.format.name.split(",")) & FORMATS) or not container.streams.audio:
                raise AudioError("unsupported_audio")
            convert = av.AudioResampler(format="flt", layout="mono", rate=RATE)
            frames = []
            samples = 0
            trailing_mp3_data = False
            for packet in container.demux(audio=0):
                if trailing_mp3_data and packet.size:
                    raise AudioError("invalid_audio")
                try:
                    decoded = packet.decode()
                except av.error.InvalidDataError:
                    if container.format.name != "mp3" or not frames or trailing_mp3_data:
                        raise
                    # Some recorder exports append a non-audio trailer as the final packet.
                    trailing_mp3_data = True
                    continue
                for frame in decoded:
                    if frame.sample_rate <= 0 or frame.samples > frame.sample_rate * limit:
                        raise AudioError("audio_too_long")
                    for output in convert.resample(frame):
                        samples += output.samples
                        if samples > limit * RATE:
                            raise AudioError("audio_too_long")
                        frames.append(output.to_ndarray().ravel())
            for output in convert.resample(None):
                samples += output.samples
                if samples > limit * RATE:
                    raise AudioError("audio_too_long")
                frames.append(output.to_ndarray().ravel())
    except (av.error.FFmpegError, EOFError, OSError):
        raise AudioError("invalid_audio") from None
    if not frames or samples < RATE // 4:
        raise AudioError("empty_audio")
    return np.concatenate(frames), samples / RATE


def transcribe_audio(payload):
    if not payload or len(payload) > MAX_UPLOAD:
        raise AudioError("audio_size_invalid")
    started = perf_counter()
    limit = min(30, max(1, int(environ.get("CLEARSLOT_AUDIO_SECONDS", "30"))))
    if not SLOT.acquire(blocking=False):
        raise AudioError("transcription_busy")
    try:
        waveform, duration = decode(payload, limit)
        name = environ.get("CLEARSLOT_WHISPER_MODEL", "small")
        directory = environ.get("CLEARSLOT_WHISPER_MODEL_DIR")
        transcript, language = ("", None) if abs(waveform).max() < .003 else model(name, directory).transcribe(waveform)
    finally:
        SLOT.release()
    return dict(transcript=transcript, detected_language=language, audio_duration_seconds=round(duration, 3),
                transcription_status="transcribed" if transcript else "no_speech",
                transcription_provider="faster_whisper", model_version=name,
                processing_ms=round((perf_counter() - started) * 1000, 2))
