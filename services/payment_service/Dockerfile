FROM python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

WORKDIR /app

COPY services/payment_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/payment_service /app/services/payment_service

ENV PYTHONPATH=/app

CMD ["uvicorn", "services.payment_service.main:app", "--host", "0.0.0.0", "--port", "8002"]
