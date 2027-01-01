# ResearchMind public demo: one image that serves the API and (optionally) the built dashboard. No model runtime, no provider client: research is disabled.
# Build:  docker build -t researchmind-demo .      Config comes only from environment variables (see docs/DEPLOYMENT.md). No secret is baked into the image.

# ---- dashboard -------------------------------------------------------------------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /w/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# Same-origin API ("/v1/...") and the "Explore Demo" button: baked in at build time, never secrets.
ENV VITE_SAME_ORIGIN=1 VITE_PUBLIC_DEMO=1
RUN npm run build

# ---- API -------------------------------------------------------------------------------------------------------------------------------
FROM python:3.13-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.lock ./
RUN pip install -r requirements.lock
COPY backend ./backend
COPY database ./database
COPY scripts/serve_cloud.py scripts/cloud_prepare.py ./scripts/
COPY --from=web /w/frontend/dist ./dashboard
RUN useradd --system --uid 10001 --no-create-home rm && chown -R rm /app
USER rm
ENV RM_DEPLOY_MODE=public_demo RM_BEHIND_TLS_PROXY=1 RM_SERVE_FRONTEND_DIR=/app/dashboard PORT=10000
EXPOSE 10000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 CMD ["python", "-c", "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','10000'), timeout=4)"]
# Prepare (idempotent: migrations, then the synthetic demo project) and serve. The migration runner takes a database lock, so two starts cannot collide.
CMD ["sh", "-c", "python scripts/cloud_prepare.py && exec python scripts/serve_cloud.py"]
