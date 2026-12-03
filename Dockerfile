FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv

COPY pyproject.toml ./
COPY ratelimiter ./ratelimiter
RUN pip install .

COPY app ./app

RUN useradd --create-home appuser
USER appuser

EXPOSE 8000

# PORT is set by hosting platforms (Render, Railway, ...); 8000 locally.
# --proxy-headers: take the client IP from X-Forwarded-For set by the proxy in front.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]


# Test runner image: same code + dev deps, used to run the cross-replica test
# from INSIDE the compose network (no host networking in the way).
FROM base AS test
USER root
RUN pip install "pytest>=8.0" "pytest-asyncio>=0.24" "httpx>=0.27"
COPY tests ./tests
USER appuser
CMD ["pytest", "-q", "-s", "-p", "no:cacheprovider", "tests/integration"]
