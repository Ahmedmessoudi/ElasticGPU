"""
Microservice d'inférence pour ElasticGPU.
Expose :
  - GET  /health  : sonde de disponibilité Kubernetes
  - POST /predict : inférence matricielle (PyTorch CUDA si disponible, sinon NumPy)
  - GET  /metrics : métriques Prometheus (débit et histogramme de latence)
"""

import os
import time
import numpy as np
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

WORKLOAD_NAME = os.getenv("WORKLOAD_NAME", "inference-service")
MODEL_DIM = int(os.getenv("MODEL_DIM", "256"))

REQUEST_COUNTER = Counter(
    "elasticgpu_inference_requests_total",
    "Nombre total de requêtes d'inférence traitées",
    ["workload"],
)
LATENCY_HISTOGRAM = Histogram(
    "elasticgpu_inference_latency_seconds",
    "Latence des requêtes d'inférence en secondes",
    ["workload"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0),
)

app = FastAPI(title="ElasticGPU Inference Service")

try:
    import torch
    DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    WEIGHTS_TORCH = torch.randn(MODEL_DIM, 10, device=DEVICE)
    BACKEND = f"torch-{DEVICE.type}"
except ImportError:
    WEIGHTS_TORCH = None
    RNG = np.random.default_rng(7)
    WEIGHTS_NP = RNG.normal(0, 0.1, size=(MODEL_DIM, 10)).astype(np.float32)
    BACKEND = "numpy-cpu"


@app.get("/health")
def health():
    return {"status": "ok", "workload": WORKLOAD_NAME, "backend": BACKEND}


@app.post("/predict")
def predict(batch_size: int = 16):
    start = time.perf_counter()
    if WEIGHTS_TORCH is not None:
        import torch
        x = torch.randn(batch_size, MODEL_DIM, device=DEVICE)
        with torch.no_grad():
            out = x @ WEIGHTS_TORCH
        if DEVICE.type == "cuda":
            torch.cuda.synchronize()
        top_class = int(out.argmax(dim=1)[0].item())
    else:
        x = np.random.default_rng().normal(0, 1, size=(batch_size, MODEL_DIM)).astype(np.float32)
        out = x @ WEIGHTS_NP
        top_class = int(np.argmax(out[0]))

    elapsed = time.perf_counter() - start
    REQUEST_COUNTER.labels(workload=WORKLOAD_NAME).inc()
    LATENCY_HISTOGRAM.labels(workload=WORKLOAD_NAME).observe(elapsed)
    return {"class": top_class, "latency_ms": round(elapsed * 1000, 3), "backend": BACKEND}


@app.get("/metrics")
def metrics():
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)
