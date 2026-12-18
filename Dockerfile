FROM public.ecr.aws/lambda/python:3.14

ENV APP_ENV=aws \
    CLEAR_AIR_ONLINE_CONFIG=configs/aws_inference.yaml \
    PYTHONUNBUFFERED=1 \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1

COPY requirements-inference.txt requirements-aws.txt /tmp/
RUN python -m pip install --no-cache-dir --only-binary=:all: --target "${LAMBDA_TASK_ROOT}" -r /tmp/requirements-aws.txt

COPY ML/ ${LAMBDA_TASK_ROOT}/ML/
COPY backend/ ${LAMBDA_TASK_ROOT}/backend/
COPY configs/aws_inference.yaml ${LAMBDA_TASK_ROOT}/configs/aws_inference.yaml
COPY configs/spatial.yaml ${LAMBDA_TASK_ROOT}/configs/spatial.yaml
COPY configs/recommendations.yaml configs/explanation.yaml ${LAMBDA_TASK_ROOT}/configs/
COPY artifacts/north-india-2025-2026/ ${LAMBDA_TASK_ROOT}/artifacts/north-india-2025-2026/
COPY data/metadata/selected_stations.csv ${LAMBDA_TASK_ROOT}/data/metadata/selected_stations.csv
COPY demo_assets/charts/ ${LAMBDA_TASK_ROOT}/demo_assets/charts/
COPY demo_assets/metrics/ ${LAMBDA_TASK_ROOT}/demo_assets/metrics/
COPY demo_assets/spatial/summary.json ${LAMBDA_TASK_ROOT}/demo_assets/spatial/summary.json
COPY demo_assets/spatial/phase41_summary.json ${LAMBDA_TASK_ROOT}/demo_assets/spatial/phase41_summary.json
COPY demo_assets/recommendations/ ${LAMBDA_TASK_ROOT}/demo_assets/recommendations/

RUN printf '%s  %s\n' b96ecb6a4491a84788b00558b5f7e1f303dd21c53202f4f2d44338251f944136 \
      artifacts/north-india-2025-2026/forecast.joblib | sha256sum --check -

CMD ["backend.aws.entrypoints.api_handler"]
