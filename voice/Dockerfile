# Sterling voice: wake word, speech-to-text and speech, on the CPU, offline. Talks to the Jabra through ALSA.
# Stages: base (deps + models + code), test (pytest on the pure parts), runtime (the default).
FROM python:3.12-slim AS base
RUN apt-get update && apt-get install -y --no-install-recommends alsa-utils && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 VOICE_MODELS=/models HF_HUB_DISABLE_TELEMETRY=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
ARG STT_MODEL=small.en
COPY fetch_models.py .
RUN python fetch_models.py ${STT_MODEL}
ENV VOICE_STT_MODEL=${STT_MODEL} HF_HUB_OFFLINE=1
# paplay and pactl, for sharing the Jabra with the desktop. Down here so the models above needn't be fetched again.
RUN apt-get update && apt-get install -y --no-install-recommends pulseaudio-utils && rm -rf /var/lib/apt/lists/*
COPY sterling_voice sterling_voice

FROM base AS test
RUN pip install --no-cache-dir pytest==8.4.2
COPY tests tests
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]

FROM base AS runtime
CMD ["python", "-m", "sterling_voice.main"]
