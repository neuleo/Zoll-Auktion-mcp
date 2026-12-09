FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    sqlite3 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml requirements.txt /app/
RUN uv pip install --system --no-cache -r requirements.txt

COPY src/ /app/src/
COPY README.md /app/

ENV PYTHONUNBUFFERED=1
ENV ZOLL_CACHE_DIR=/data/cache
ENV ZOLL_PUBLIC_BASE_URL=http://localhost:8087

EXPOSE 8087

CMD ["python", "-m", "src.server", "--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8087"]
