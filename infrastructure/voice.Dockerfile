FROM public.ecr.aws/lambda/python:3.14

COPY requirements-voice.txt /tmp/requirements-voice.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements-voice.txt

COPY Audio/ ${LAMBDA_TASK_ROOT}/Audio/
COPY whisper-small/ /opt/whisper-small/
RUN printf '%s  %s\n' 3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671 \
    /opt/whisper-small/model.bin | sha256sum --check -

ENV CLEARSLOT_WHISPER_MODEL=small \
    CLEARSLOT_WHISPER_MODEL_DIR=/opt/whisper-small \
    CLEARSLOT_AUDIO_SECONDS=30 \
    OMP_NUM_THREADS=2
CMD ["Audio.worker.handler"]
