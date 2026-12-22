FROM python:3.13-slim
# DejaVu covers Latin, Greek, Cyrillic and Arabic; fribidi enables right-to-left shaping in Pillow.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core libfribidi0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
VOLUME /data
EXPOSE 8080
HEALTHCHECK CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"
# Runs as root (compose.public.yaml overrides this) because BlueZ's D-Bus policy only reliably lets root control the adapter.
# No access log: in public mode the MCP path is a secret.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--ws-max-size", "65536"]
