FROM python:3.12-slim

# For text in image exports and previews: fonts for most scripts, and fribidi, which Pillow
# needs to join letters (Hindi, Arabic) and to order right-to-left text. postgresql-client has pg_dump,
# for backups: it must be at least as new as the database server (17 on Debian 13)
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-dejavu-core fonts-dejavu-extra fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji libfribidi0 postgresql-client && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server server
COPY frontend frontend

RUN useradd --uid 1000 app && mkdir /data && chown app /data
USER app
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
VOLUME /data
EXPOSE 8000

# One process only: live updates are kept in memory. The port is reachable only by
# the proxy in docker-compose.yml, so its forwarded headers can be trusted.
CMD ["uvicorn", "server.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
