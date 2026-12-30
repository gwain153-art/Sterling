# The soundbar as a Sendspin player, which Music Assistant can keep in time with a HomePod. It plays through the same shared
# mixer as the plain Soundbar player (soundbar/), which stays: alarms use that one, as it needs no other speaker.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libportaudio2 libasound2-plugins && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir sendspin==9.1.0
COPY player.py /player.py
# --settings-dir: who it is to Music Assistant (kept in data/, so it's the same player after a rebuild).
CMD ["python", "/player.py", "daemon", "--url", "ws://127.0.0.1:8927/sendspin", "--port", "8937", "--name", "Both speakers", \
     "--audio-device", "soundbar", "--hardware-volume", "false", "--disable-mpris", "--settings-dir", "/cfg"]
