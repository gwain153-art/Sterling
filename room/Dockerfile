# Blender (as the Python package bpy), to build the 3D room and work its light out once. Only used by deploy/room.sh;
# nothing from here runs on the wall. About 1.3 GB.
FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libx11-6 libxrender1 libxxf86vm1 libxfixes3 libxi6 \
    libxkbcommon0 libsm6 libice6 libgl1 libegl1 libgomp1 libxext6 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir bpy==4.5.18 pillow
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
