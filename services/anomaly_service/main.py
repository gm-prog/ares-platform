from fastapi import FastAPI, HTTPException, status
from services.anomaly_service.model import AnomalyDetector, DetectorNotReadyError
from services.anomaly_service.schemas import AnomalyResponse, MetricVectorPayload

app = FastAPI(
    title="ARES Platform - ML Anomaly Detection Service",
    version="0.1.0"
)

detector = AnomalyDetector()

@app.get("/healthz", status_code=status.HTTP_200_OK)
def health_check():
    return {"status": "healthy", "service": "anomaly_service"}

@app.get("/api/v1/detector/status", status_code=status.HTTP_200_OK)
def detector_status():
    """Read-only readiness and safe artifact metadata (never file paths)."""
    return detector.status()

@app.post("/api/v1/detect", response_model=AnomalyResponse, status_code=status.HTTP_200_OK)
def detect_anomaly(payload: MetricVectorPayload):
    if not detector.is_ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "detector_not_ready",
                "message": "detector has no trained weights",
            },
        )
    try:
        return detector.detect(payload)
    except DetectorNotReadyError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "detector_not_ready", "message": str(e)},
        ) from e
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Inference error: {str(e)}"
        )
