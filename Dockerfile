FROM node:22-bookworm-slim AS frontend
WORKDIR /frontend
RUN corepack enable && corepack prepare pnpm@10.28.2 --activate
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM ghcr.io/astral-sh/uv:0.10.2 AS uv
FROM python:3.13-slim-bookworm AS backend
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home app \
    && mkdir /runtime && chown app:app /runtime
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH" \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
RUN uv run --no-sync python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"
COPY src/ src/
RUN uv sync --frozen --no-dev
USER app
RUN --network=none uv run --no-sync python -c "import tiktoken; assert tiktoken.get_encoding('o200k_base').encode('Проверка токенизатора')"

FROM backend AS metro-mcp
EXPOSE 8082
CMD ["uvicorn", "app.integrations.metro_mcp:create_app", "--factory", "--host", "0.0.0.0", "--port", "8082", "--no-access-log"]

FROM backend AS web
COPY --from=frontend /frontend/dist frontend/dist/
EXPOSE 8080
CMD ["meal-app"]
