FROM python:3.12-slim

# postgresql-client-16, pinned to match the `db` service's postgres:16 image
# (worker's daily encrypted backup, pulse.backup.db_backup) -- Debian trixie's
# own repos only carry client 17, and pg_restore from a 17 client against a 16
# server chokes on session-setup GUCs the 16 server doesn't know (e.g.
# "transaction_timeout"), found during the 2026-11-15 restore drill. libgomp1
# is the OpenMP runtime LightGBM needs at import time.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates gnupg curl \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc | gpg --dearmor -o /usr/share/keyrings/pgdg.gpg \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/keyrings/pgdg.gpg] http://apt.postgresql.org/pub/repos/apt $VERSION_CODENAME-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY config ./config
COPY src ./src
RUN uv sync --frozen --no-dev

RUN useradd --create-home --uid 1000 pulse
USER pulse

EXPOSE 8000
CMD ["uvicorn", "pulse.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
