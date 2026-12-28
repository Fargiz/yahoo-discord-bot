FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --no-create-home bot \
    && install -d -o bot -g bot -m 700 /data

COPY main.py .
COPY yahoo yahoo

USER bot
VOLUME /data

# Unhealthy when it hasn't been connected to Discord for 5 minutes
HEALTHCHECK --interval=1m --start-period=2m CMD ["python", "-c", "import os, sys, time; sys.exit(time.time() - os.path.getmtime('/data/heartbeat') > 300)"]

CMD ["python", "main.py"]
