# Single image, three Cloud Run job entrypoints
# (jobs.refresh_apify | jobs.refresh_off | jobs.refresh_nass).
# Each Cloud Run job overrides args = ["-m", "jobs.<entrypoint>"].

FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY db ./db
COPY ingest ./ingest
COPY jobs ./jobs
COPY pricing_engine ./pricing_engine

# Default to listing the three job entrypoints. Cloud Run jobs override
# this with command=["python"] args=["-m", "jobs.refresh_<x>"].
CMD ["python", "-c", "print('Override args with -m jobs.refresh_apify | refresh_off | refresh_nass')"]
