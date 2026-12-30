FROM python:3.13-slim

WORKDIR /app
RUN pip install --no-cache-dir uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache
COPY formznab ./formznab

USER 65534:65534
ENV PATH=/app/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 9999
# One worker, so the caches are shared. A season search can take a while.
CMD ["gunicorn", "--bind", "0.0.0.0:9999", "--workers", "1", "--threads", "8", \
     "--timeout", "300", "--worker-tmp-dir", "/dev/shm", "--no-control-socket", \
     "formznab.app:create_app()"]
