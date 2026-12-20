# FICTIONAL reference engagement: the review service for the invented City of Quillfield. Deploy-ready, not deployed.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY deployments ./deployments
COPY data ./data
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"

RUN useradd --create-home --uid 10001 bidesk && chown -R bidesk /app
USER bidesk

EXPOSE 8000
CMD ["bidesk", "serve", "--host", "0.0.0.0", "--port", "8000"]
