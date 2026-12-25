# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm AS build
WORKDIR /build
RUN python -m venv /venv
COPY requirements.txt .
RUN /venv/bin/pip install --no-cache-dir --require-hashes -r requirements.txt

FROM python:3.12-slim-bookworm AS base
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin tomato
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/srv
WORKDIR /srv
COPY --from=build /venv /venv
COPY alembic.ini start.sh ./
COPY migrations migrations
COPY app app
USER tomato
EXPOSE 8000
# exec form, so SIGTERM reaches uvicorn directly. Idle connections outlive a load balancer's usual
# 60 seconds; closing first would fail the request it is just sending.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20", "--timeout-keep-alive", "75"]

# Tests and the simulator; never deployed.
FROM base AS dev
USER root
COPY requirements-dev.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements-dev.txt
COPY pyproject.toml ./
COPY scripts scripts
COPY tests tests
USER tomato

# Last, because hosts that cannot choose a stage build the last one.
FROM base AS runtime
