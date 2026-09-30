from fastapi import FastAPI, HTTPException, status
from services.anomaly_service.model import AnomalyDetector
from services.anomaly_service.schemas import AnomalyResponse, MetricVectorPayload

app = FastAPI(
    title="ARES Platform - ML Anomaly Detection Service",
    version="0.1.0"
)

detector = AnomalyDetector()

@app.get("/healthz", status_code=status.HTTP_200_OK)
def health_check():
    return {"status": "healthy", "service": "anomaly_service"}

@app.post("/api/v1/detect", response_model=AnomalyResponse, status_code=status.HTTP_200_OK)
def detect_anomaly(payload: MetricVectorPayload):
    try:
        return detector.detect(payload)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Inference error: {str(e)}"
        )
