FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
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
