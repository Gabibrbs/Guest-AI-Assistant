# Image for the guest assistant: the app's code and libraries, ready to run with gunicorn.
# Secrets (.env) and client data (dados/) are NOT in the image: docker-compose.yml passes
# them in when the container starts.

# A small official image with Python 3.12 (Debian without extra tools).
FROM python:3.12-slim

# Python settings for containers:
# - no .pyc files (the container is thrown away anyway);
# - print() and logs appear at once in "docker compose logs", not in batches.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Every command below runs in /app (created if missing).
WORKDIR /app

# 1) Libraries first. Docker keeps each step in a cache: as long as requirements.txt does
#    not change, this slow step is reused and a code change rebuilds in seconds.
#    gunicorn (the production server) is only needed here, not on Windows, so it is not
#    in requirements.txt.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "gunicorn>=23"

# 2) Then the code (this layer changes often, so it comes last).
COPY . .

# A normal user without admin rights. If someone found a flaw in the app, they would not be
# root inside the container. It owns dados/, where the app writes guides and counters.
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/dados \
    && chown appuser:appuser /app/dados
USER appuser

# The ports the servers listen on (documentation; docker-compose.yml opens them on the computer):
# 8000 for the guest and host pages (gunicorn), 8001 for the REST API (uvicorn, the "api" service).
EXPOSE 8000 8001

# gunicorn runs `application` from wsgi.py:
# - 0.0.0.0: listen on the container's network, not only inside it (127.0.0.1 would not be
#   reachable from the browser on the computer);
# - 2 workers x 4 threads: up to 8 guests waiting for an answer at the same time. The
#   conversations and counters are files in dados/, so every worker sees the same data;
# - timeout 60 s: a question can wait up to GEMINI_MAX_WAIT_SECONDS (40 s by default) for
#   Gemini, and gunicorn's default of 30 s would cut it.
# (The "api" service in docker-compose.yml replaces this command with uvicorn.)
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", "--timeout", "60", "wsgi:application"]
