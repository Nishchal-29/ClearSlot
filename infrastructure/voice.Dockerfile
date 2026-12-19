FROM public.ecr.aws/lambda/python:3.14

COPY requirements-voice.txt /tmp/requirements-voice.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements-voice.txt

COPY Audio/ ${LAMBDA_TASK_ROOT}/Audio/
COPY whisper-base/ /opt/whisper-base/
RUN printf '%s  %s\n' d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9 \
    /opt/whisper-base/model.bin | sha256sum --check -

ENV CLEARSLOT_WHISPER_MODEL=base \
    CLEARSLOT_WHISPER_MODEL_DIR=/opt/whisper-base \
    CLEARSLOT_AUDIO_SECONDS=30 \
    CLEARSLOT_WHISPER_THREADS=2 \
    CLEARSLOT_WHISPER_BEAM_SIZE=1 \
    OMP_NUM_THREADS=2
CMD ["Audio.worker.handler"]
