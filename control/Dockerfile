FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PATH="/opt/venv/bin:$PATH"

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl libatomic1 \
 && rm -rf /var/lib/apt/lists/*

# uv (same version as local) + ngrok agent v3 for the fixed static domain
RUN pip install --no-cache-dir uv==0.12.5 \
 && curl -fsSL https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.tgz | tar -xz -C /usr/local/bin

WORKDIR /app/control
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev \
 && /opt/venv/bin/playwright install --with-deps chromium

COPY app ./app
COPY docker-entrypoint.sh /usr/local/bin/kaggle-entrypoint
RUN chmod +x /usr/local/bin/kaggle-entrypoint

EXPOSE 8787
ENTRYPOINT ["/usr/local/bin/kaggle-entrypoint"]
