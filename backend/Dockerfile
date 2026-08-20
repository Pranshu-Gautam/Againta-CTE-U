# Backend image for the CTE Agent reasoning service.
#
# Runs the FastAPI transport over the in-memory session store. No database, no
# queue, no reverse proxy -- the prototype keeps state in the process, and
# packaging it is convenience for an evaluator, not a production deployment.

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv

# Dependency layer: copy metadata first so edits to app code reuse the cache.
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir .

# Non-root: the container has no reason to run privileged.
RUN useradd --create-home --uid 10001 cte
USER cte

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3     CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health')"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
