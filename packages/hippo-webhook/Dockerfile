FROM public.ecr.aws/docker/library/python:3.15-slim

COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:1.1.0 /lambda-adapter /opt/extensions/lambda-adapter

WORKDIR /var/task

COPY pyproject.toml ./
COPY hippo-webhook/ ./hippo-webhook/
RUN python -m pip install --no-cache-dir .

ENV AWS_LWA_PORT=8080
ENV AWS_LWA_READINESS_CHECK_PROTOCOL=tcp
ENV XDG_RUNTIME_DIR=/tmp

CMD ["gunicorn", "--bind=0.0.0.0:8080", "--workers=1", "--chdir=/var/task/hippo-webhook", "app:app"]
