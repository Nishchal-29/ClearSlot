from encoder import Encoder
from transcribe import Transcriber
from pathlib import Path


class Audio:
    def __init__(self):
        self.transcriber = Transcriber()
        self.encoder = Encoder()

    def process_audio(self, file_path, previous_context=None):
        file_path = Path(file_path)
        if not file_path.exists():
            raise FileNotFoundError(
                f"Audio file not found: {file_path}"
            )
        if file_path.suffix.lower() != ".wav":
            raise ValueError("Only WAV audio files are supported.")
        transcript = self.transcriber.transcribe_audio(
            file_path=str(file_path)
        )
        if not transcript.strip():
            raise ValueError("No speech was detected in the audio.")
        print("Transcription:", transcript, flush=True)
        response = self.encoder.encode(
            transcript=transcript,
            previous_context=previous_context
        )
        return response
