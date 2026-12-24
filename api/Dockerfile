FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /srv/api
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache
COPY migrations ./migrations
COPY app ./app
RUN useradd --system --uid 10001 rag && mkdir -p /data/storage && chown rag /data/storage
USER rag
ENV PATH="/srv/api/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
