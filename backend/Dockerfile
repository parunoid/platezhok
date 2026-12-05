FROM python:3.12.16-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /uvx /bin/

RUN useradd --create-home --uid 10001 --user-group app

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY src ./src
COPY alembic.ini ./
COPY alembic ./alembic

RUN uv sync --frozen --no-dev --no-editable \
    && chown -R app:app /app

USER app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp

EXPOSE 8000

CMD ["uvicorn", "platezhok.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
