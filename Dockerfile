FROM node:22-bookworm-slim AS ui
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim-bookworm
ENV PYTHON_DOTENV_DISABLED=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 REFRESH_SCHEDULER=0 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PORT=8000
WORKDIR /srv
COPY pyproject.toml .
COPY scenario_modeling ./scenario_modeling
COPY backend ./backend
WORKDIR /srv/backend
RUN pip install --no-cache-dir -r requirements.txt && python -m scenario_modeling.install_bundle
COPY --from=ui /web/dist /srv/frontend/dist
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/api/health',timeout=3)"
CMD ["sh","-ec","test -n \"$DATABASE_URL\" && exec python -m uvicorn web:app --host 0.0.0.0 --port \"$PORT\" --limit-concurrency 40 --no-access-log"]
