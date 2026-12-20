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
# data/labels (the answer key) is excluded in .dockerignore, so the image cannot serve the oracle config.
COPY data ./data
COPY evals/configs.yaml ./evals/configs.yaml
COPY evals/recordings ./evals/recordings
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"

RUN useradd --create-home --uid 10001 bidesk && mkdir -p /app/out && chown -R bidesk /app
USER bidesk

# Worksheets, decision logs and the ERP outbox live here; mount a volume so they survive a new container.
VOLUME ["/app/out"]
EXPOSE 8000
# serve uses the recommended config in evals/configs.yaml and exits if its recordings are missing.
CMD ["bidesk", "--out", "/app/out", "serve", "--host", "0.0.0.0", "--port", "8000"]
