# Where a job's own code runs (deploy/jobs.py): no internet, and only the folders the job has. So what it may need is in here.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends nodejs git zip unzip poppler-utils imagemagick ffmpeg fonts-dejavu fonts-liberation \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy pandas matplotlib openpyxl python-docx python-pptx reportlab pypdf pillow beautifulsoup4 lxml markdown pytest
ENV HOME=/tmp MPLCONFIGDIR=/tmp PYTHONDONTWRITEBYTECODE=1
