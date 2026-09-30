import pytest
from fastapi.testclient import TestClient
from services.payment_service.main import app

client = TestClient(app)

def test_payment_healthz():
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["service"] == "payment_service"

def test_nominal_payment():
    payload = {"account_id": "acc_99", "amount_usd": 100.0}
    response = client.post("/api/v1/pay", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "SUCCESS"
    assert data["amount_usd"] == 100.0

def test_fault_injection_configuration():
    fault_payload = {"inject_latency_ms": 100.0, "error_rate_pct": 100.0}
    config_res = client.post("/api/v1/faults/configure", json=fault_payload)
    assert config_res.status_code == 200

    pay_payload = {"account_id": "acc_99", "amount_usd": 50.0}
    pay_res = client.post("/api/v1/pay", json=pay_payload)
    assert pay_res.status_code == 500
