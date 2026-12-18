from faster_whisper import WhisperModel

class Transcriber:
    def __init__(self, model_size="small"):
        self.model = WhisperModel(
            "small",
            device="cpu",
            compute_type="int8"
        )

    def transcribe_audio(self,file_path):
        segments, info = self.model.transcribe(
            file_path,
            beam_size=5
        )
        transcript = " ".join(
            segment.text for segment in segments
        )
        return transcript


if __name__ == "__main__":
    file_path="D:/projects/ClearSlot/Audio/test/sample.wav"
    transcriber=Transcriber()
    text=transcriber.transcribe_audio(file_path)
    print("Transcript : ",text)