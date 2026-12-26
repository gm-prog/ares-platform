FROM python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
PYTHONUNBUFFERED=1

COPY services/incident_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8003

ENV PORT=8003
#: Runtime directory for the local SQLite database; mounted as a named volume
#: by docker-compose so incident state survives container restarts.
ENV ARES_INCIDENT_DB_PATH=/app/data/runtime/ares.db
RUN mkdir -p /app/data/runtime

HEALTHCHECK --interval=5s --timeout=3s --retries=3 \
CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8003/healthz')" || exit 1

CMD ["uvicorn", "services.incident_service.main:app", "--host", "0.0.0.0", "--port", "8003"]
