# Backend API image. Build from the repository root:
#   docker build -f backend/Dockerfile -t fashion-stylist-api .
#
# The source keeps the repository layout (/app/backend/app/...), so REPOSITORY_ROOT
# resolves to /app and the bundled assets, migrations and Alembic config are found.
# Dependencies are installed from pyproject.toml under constraints.txt, the versions
# the test suite passed with; the application itself is not installed as a package.

FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app/backend

COPY backend/pyproject.toml backend/constraints.txt ./
RUN python -c "import tomllib; deps = tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']; open('/tmp/requirements.txt', 'w').write('\n'.join(deps) + '\n')" \
    && pip install -c constraints.txt -r /tmp/requirements.txt alembic \
    && rm /tmp/requirements.txt

RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app --no-create-home app \
    && mkdir -p /models /app/data /app/scripts \
    && chown app:app /models /app/data

COPY --chown=app:app backend/alembic.ini ./
COPY --chown=app:app backend/migrations ./migrations
COPY --chown=app:app backend/app ./app
COPY --chown=app:app backend/models/fashion_clip_features.npy ./models/
COPY --chown=app:app scripts/download_yolo_world_model.py /app/scripts/
COPY --chown=app:app backend/scripts/create_invite_code.py backend/scripts/set_user_credentials.py \
    backend/scripts/media_backup.py backend/scripts/delete_user.py ./scripts/

USER app

# The detector model lives on a volume; fetch it once with
#   python /app/scripts/download_yolo_world_model.py --output /models/yolov8s-worldv2.onnx
ENV YOLO_WORLD_MODEL_PATH=/models/yolov8s-worldv2.onnx
VOLUME ["/models"]

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"]

# One worker: ingestion runs as an in-process background task and the cleanup
# scheduler runs inside the API process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
