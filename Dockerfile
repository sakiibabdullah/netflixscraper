# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY alembic.ini ./
COPY alembic ./alembic
COPY top10 ./top10
RUN useradd --create-home --uid 1000 app && mkdir -p /data && chown app:app /data

# --- website: no browser, no Netflix credentials, read-only DB user ---
FROM base AS web
USER app
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"
CMD ["python", "-m", "top10", "web", "--host", "0.0.0.0", "--port", "8000"]

# --- collector: Chromium + scheduler ---
FROM base AS collector
# libatomic1: needed by Playwright's bundled Node driver, missing from the slim image
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && playwright install --with-deps chromium && chmod -R a+rX /ms-playwright
USER app
CMD ["sh", "-c", "python -m top10 migrate && exec python -m top10 schedule"]
