FROM python:3.12-slim
WORKDIR /srv
# Build context is the repo root (see docker-compose.yml): the worker
# reuses the backend package and adds its own entrypoint.
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend ./backend
COPY worker ./worker
CMD ["python", "worker/main.py"]
