FROM python:3.11.6-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so this layer is cached until requirements.txt changes.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY pyproject.toml Makefile ./
COPY src ./src
COPY tests ./tests

RUN useradd --create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/out \
    && chown -R app:app /app
USER app

# One command: audits the dev and heldout sample streams end to end.
CMD ["python", "-m", "voiceaudit", "run"]