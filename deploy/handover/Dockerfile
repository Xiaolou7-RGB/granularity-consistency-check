ARG PYTHON_IMAGE=python:3.12-slim
ARG UV_IMAGE=ghcr.io/astral-sh/uv:latest
FROM ${UV_IMAGE} AS uv
FROM ${PYTHON_IMAGE}
COPY --from=uv /uv /usr/local/bin/uv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never TZ=Asia/Shanghai
WORKDIR /app
COPY project/pyproject.toml project/uv.lock project/.python-version ./
RUN uv sync --frozen --no-install-project
COPY project/ ./
RUN useradd --uid 10001 --create-home appuser && mkdir -p /app/data && chown appuser:appuser /app/data
ENV PATH="/app/.venv/bin:$PATH" DATA_DIR=/app/data
USER appuser
EXPOSE 8000
ENTRYPOINT ["python", "deploy/handover/entrypoint.py"]
