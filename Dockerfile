# Sterling core: the brain service that serves the wall and phone apps.
# Stages: base (deps + code), test (base + pytest + tests), runtime (the default, used by docker compose).
#   Run the tests with no Python on the host:  docker build --target test -t sterling-test . && docker run --rm sterling-test
FROM python:3.12-slim AS base
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/app/data WEB_DIR=/app/web
# libatomic1: needed by Playwright's driver, which controls Sterling's Chrome window on the host (browser.py)
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/*
COPY core/requirements.txt core/requirements.txt
RUN pip install --no-cache-dir -r core/requirements.txt
# The small local embedding model for contextual memory (recall.py), fetched once at build so it runs offline.
ENV EMBED_MODELS=/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/models')"
ENV HF_HUB_OFFLINE=1
COPY core/sterling core/sterling
COPY web web
WORKDIR /app/core

FROM base AS test
COPY core/requirements-dev.txt requirements-dev.txt
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY core/pytest.ini pytest.ini
COPY core/tests tests
COPY deploy /app/deploy
COPY room /app/room
COPY docs /app/docs
COPY .gitignore /app/.gitignore
ENV DATA_DIR=/tmp/sterling-test-data
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]

FROM base AS runtime
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
# One socket for IPv6 and IPv4: phones find the box as sterling.local, which can resolve to IPv6 only.
CMD ["python", "-m", "sterling.serve"]
