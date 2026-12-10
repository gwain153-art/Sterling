# Sterling core: the brain service that serves the wall and phone apps.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/app/data WEB_DIR=/app/web
COPY core/requirements.txt core/requirements.txt
RUN pip install --no-cache-dir -r core/requirements.txt
COPY core/sterling core/sterling
COPY web web
WORKDIR /app/core
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["uvicorn", "sterling.main:get_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
