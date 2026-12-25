FROM python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
PYTHONUNBUFFERED=1

COPY services/anomaly_service/requirements.txt services/anomaly_service/requirements-torch-cpu.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir -r requirements-torch-cpu.txt

COPY . .

EXPOSE 8001

HEALTHCHECK --interval=5s --timeout=3s --retries=3 \
CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/healthz')" || exit 1

CMD ["uvicorn", "services.anomaly_service.main:app", "--host", "0.0.0.0", "--port", "8001"]
