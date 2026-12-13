# The soundbar as a Music Assistant player: squeezelite, found by MA's Squeezelite provider on this machine.
FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends squeezelite && rm -rf /var/lib/apt/lists/*
# -o soundbar: the shared mixer in /etc/asound.conf (mounted by docker-compose).
# -a 80:4::0: 80 ms ALSA buffer, no mmap. With mmap through the shared dmix mixer, squeezelite took the
#   stream from Music Assistant but never got it out to the sound card (silence while MA said "playing").
# -C 5: let go of the sound device after 5 s of silence.
# -s 127.0.0.1: Music Assistant on this machine (no need to wait for discovery).
# -m: a fixed player id, so MA keeps its settings for it across rebuilds.
CMD ["squeezelite", "-n", "Soundbar", "-o", "soundbar", "-a", "80:4::0", "-C", "5", "-s", "127.0.0.1", "-m", "02:51:0b:a8:00:01"]
