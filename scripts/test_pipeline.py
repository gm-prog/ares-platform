import time
import requests
import sys

PAYMENT_SERVICE_URL = "http://127.0.0.1:8002"
ANOMALY_SERVICE_URL = "http://127.0.0.1:8001"

def print_header(title: str):
    print("\n" + "=" * 65)
    print(f"  {title}")
    print("=" * 65)

def check_service_health():
    print_header("1. PRE-CHECK: Verifying Microservice Connectivity")
    for name, url in [("Payment Target", PAYMENT_SERVICE_URL), ("Anomaly Detector", ANOMALY_SERVICE_URL)]:
        try:
            resp = requests.get(f"{url}/healthz", timeout=3)
            if resp.status_code == 200:
                print(f"[OK] {name} is alive on {url}")
            else:
                print(f"[FAIL] {name} returned status code {resp.status_code}")
                sys.exit(1)
        except Exception:
            print(f"[ERROR] Could not connect to {name} at {url}. Is Uvicorn running?")
            sys.exit(1)

def configure_faults(latency_ms: float, error_rate_pct: float):
    payload = {"inject_latency_ms": latency_ms, "error_rate_pct": error_rate_pct}
    resp = requests.post(f"{PAYMENT_SERVICE_URL}/api/v1/faults/configure", json=payload)
    return resp.json()

def run_traffic_cycle(cycle_name: str, num_requests: int = 20):
    print(f"\n---> Running Traffic Cycle: {cycle_name} ({num_requests} requests)")
    latencies = []
    errors = 0

    for i in range(num_requests):
        start_time = time.time()
        try:
            resp = requests.post(
                f"{PAYMENT_SERVICE_URL}/api/v1/pay",
                json={"account_id": f"acc_{i}", "amount_usd": 49.99},
                timeout=5
            )
            elapsed = (time.time() - start_time) * 1000.0
            latencies.append(elapsed)

            if resp.status_code != 200:
                errors += 1
        except requests.exceptions.Timeout:
            latencies.append(5000.0)
            errors += 1
        except Exception:
            errors += 1

        time.sleep(0.1)

    avg_latency = sum(latencies) / len(latencies) if latencies else 0.0
    error_rate = (errors / num_requests) * 100.0

    print(f"     Metrics Collected -> Avg Latency: {avg_latency:.2f} ms | Error Rate: {error_rate:.1f}%")

    # Correct schema fields required by FastAPI Pydantic Model
    telemetry_payload = {
        "latency_ms": avg_latency,
        "error_rate_pct": error_rate,
        "cpu_usage_pct": 25.0,
        "packet_loss_pct": 0.0
    }

    infer_resp = requests.post(f"{ANOMALY_SERVICE_URL}/api/v1/detect", json=telemetry_payload)
    if infer_resp.status_code != 200:
        print(f"[FAIL] Anomaly detector returned HTTP {infer_resp.status_code}: {infer_resp.text}")
        sys.exit(1)

    result = infer_resp.json()

    is_anomalous = result.get("anomaly_detected", result.get("is_anomaly", False))
    loss = result.get("reconstruction_loss", 0.0)

    print(f"     Anomaly Model Result -> Anomaly Detected: {is_anomalous} | Loss: {loss:.6f}")
    return is_anomalous

def main():
    check_service_health()

    print_header("2. PHASE 1: Baseline Nominal Operations")
    configure_faults(latency_ms=0.0, error_rate_pct=0.0)
    nominal_anomaly = run_traffic_cycle("Baseline Normal Traffic")
    assert not nominal_anomaly, "[FAIL] Anomaly detected during baseline traffic!"
    print("[PASS] System baseline behavior confirmed healthy.")

    print_header("3. PHASE 2: Chaos Injection (500ms Latency + 50% Error Rate)")
    configure_faults(latency_ms=500.0, error_rate_pct=50.0)
    chaos_anomaly = run_traffic_cycle("Degraded Traffic under Fault Injection")
    assert chaos_anomaly, "[FAIL] Anomaly engine failed to trigger on degraded traffic!"
    print("[PASS] Closed-loop anomaly detection successfully triggered by PyTorch Autoencoder!")

    print_header("4. PHASE 3: Recovery & Clearing Faults")
    configure_faults(latency_ms=0.0, error_rate_pct=0.0)
    recovery_anomaly = run_traffic_cycle("Post-Recovery Traffic")
    assert not recovery_anomaly, "[FAIL] Anomaly detected after fault cleanup!"
    print("[PASS] System successfully returned to normal state.")

    print_header("SUCCESS: Closed-Loop Integration Test Complete!")

if __name__ == "__main__":
    main()
