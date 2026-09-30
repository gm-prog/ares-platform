import pytest
from fastapi.testclient import TestClient
from services.anomaly_service.main import app

client = TestClient(app)

def test_anomaly_healthz():
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["service"] == "anomaly_service"

def test_anomaly_detection_nominal():
    payload = {
        "cpu_usage_pct": 15.0,
        "latency_ms": 45.0,
        "error_rate_pct": 0.01,
        "packet_loss_pct": 0.0
    }
    response = client.post("/api/v1/detect", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert "is_anomaly" in data
    assert "reconstruction_loss" in data

def test_anomaly_detection_invalid_payload():
    payload = {
        "cpu_usage_pct": 150.0,
        "latency_ms": 45.0,
        "error_rate_pct": 0.01,
        "packet_loss_pct": 0.0
    }
    response = client.post("/api/v1/detect", json=payload)
    assert response.status_code == 422
