FROM python:3.11-slim

WORKDIR /app

COPY services/payment_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/payment_service /app/services/payment_service

ENV PYTHONPATH=/app

CMD ["uvicorn", "services.payment_service.main:app", "--host", "0.0.0.0", "--port", "8002"]
