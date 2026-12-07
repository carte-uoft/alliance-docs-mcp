FROM ghcr.io/astral-sh/uv:python3.12-bookworm

WORKDIR /app

ENV UV_PROJECT_ENVIRONMENT=.venv
ENV PATH="/app/.venv/bin:${PATH}"

# Install third-party dependencies first for layer caching
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# Copy application source and committed docs seed, then install the project
COPY . .
RUN uv sync --frozen --no-dev

ENV DOCS_SEED_DIR=/app/docs
ENV DOCS_DIR=/data/docs
ENV MEDIAWIKI_API_URL=https://docs.alliancecan.ca/mediawiki/api.php
ENV USER_AGENT=AllianceDocsMCP/1.0
ENV PYTHONUNBUFFERED=1

VOLUME ["/data"]

RUN chmod +x docker-entrypoint.sh

EXPOSE 8080

CMD ["/app/docker-entrypoint.sh"]
