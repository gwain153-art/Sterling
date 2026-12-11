# Browser tests for the phone and wall pages (Playwright + Chromium), so the box needs no Node or Python deps.
#   docker build -t sterling-e2e core/tests/e2e
#   docker run --rm --network host -v "$PWD:/repo" -w /repo sterling-e2e python core/tests/e2e/run_ui.py
FROM python:3.12-slim
RUN pip install --no-cache-dir playwright==1.58.0 && playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*
