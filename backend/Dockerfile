FROM python:3.12-slim-bookworm AS deps
WORKDIR /build
COPY backend/requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.9.1 \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt \
    && /opt/venv/bin/pip check

FROM python:3.12-slim-bookworm
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/home/api/huggingface_cache

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 api \
    && install -d -o api -g api "$HF_HOME"

WORKDIR /app/backend
COPY --from=deps /opt/venv /opt/venv
COPY backend/*.py ./
COPY backend/core/ ./core/
COPY backend/migrations/003_chat_history.sql ./migrations/
USER api
RUN python -c "import main, ucel, sentence_transformers, rapidocr_onnxruntime"
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).close()"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
