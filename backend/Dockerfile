# Build from the repo root (see docker-compose.yml): the app reads /seed/registry.yaml at startup,
# and app/registry.py resolves it as <app dir>/../../seed. Keep WORKDIR /srv: the app must be
# imported from /srv/app (not site-packages), or that path no longer points at /seed.
FROM python:3.12-slim
WORKDIR /srv
COPY backend/pyproject.toml ./
COPY backend/app ./app
COPY seed /seed
RUN pip install --no-cache-dir .
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
