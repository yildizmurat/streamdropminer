FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SDM_HOST=0.0.0.0 \
    SDM_PORT=8765 \
    SDM_HEADLESS=true \
    SDM_DATA_DIR=/app/data

WORKDIR /app

COPY requirements-core.txt ./
RUN pip install --no-cache-dir -r requirements-core.txt

COPY main.py THIRD_PARTY_NOTICES.md ./
COPY dropminer ./dropminer
COPY .env.example ./

RUN mkdir -p /app/data
VOLUME ["/app/data"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os, urllib.request; p=os.getenv('SDM_PORT','8765'); urllib.request.urlopen(f'http://127.0.0.1:{p}/api/health', timeout=4)" || exit 1

CMD ["python", "main.py", "--headless"]
