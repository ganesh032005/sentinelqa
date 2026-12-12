FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends git docker.io \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY sentinelqa ./sentinelqa
COPY pyproject.toml README.md ./
RUN pip install --no-deps .
ENV SENTINEL_DATA_DIR=/data SENTINEL_SANDBOX=docker SENTINEL_ALLOW_LOCAL_SANDBOX=false
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/api/health')"
CMD ["uvicorn", "sentinelqa.api:app", "--host", "0.0.0.0", "--port", "8000"]
