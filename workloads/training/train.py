"""
Workload d'entraînement représentatif pour ElasticGPU.
Supporte automatiquement PyTorch CUDA (si un GPU réel est disponible)
et se replie proprement sur NumPy/CPU (pour les tests sous fake-gpu-operator).
"""

import argparse
import json
import os
import signal
import sys
import time
import numpy as np

STOP_REQUESTED = False


def handle_sigterm(signum, frame):
    """Capture SIGTERM pour journaliser proprement une préemption Kubernetes."""
    global STOP_REQUESTED
    STOP_REQUESTED = True
    print(json.dumps({"event": "preemption_signal_received", "signal": signum, "ts": time.time()}), flush=True)


signal.signal(signal.SIGTERM, handle_sigterm)


def run_numpy_training(epochs: int, steps_per_epoch: int, batch_size: int, dim: int, step_delay: float):
    """Entraînement synthétique MLP 2 couches en NumPy (léger et portable)."""
    rng = np.random.default_rng(42)
    w1 = rng.normal(0, 0.05, size=(dim, dim)).astype(np.float32)
    w2 = rng.normal(0, 0.05, size=(dim, 10)).astype(np.float32)
    lr = 1e-3

    for epoch in range(1, epochs + 1):
        epoch_loss = 0.0
        for step in range(1, steps_per_epoch + 1):
            if STOP_REQUESTED:
                return False
            x = rng.normal(0, 1, size=(batch_size, dim)).astype(np.float32)
            y_idx = rng.integers(0, 10, size=(batch_size,))
            h = np.maximum(0.0, x @ w1)
            logits = h @ w2
            logits -= logits.max(axis=1, keepdims=True)
            probs = np.exp(logits)
            probs /= probs.sum(axis=1, keepdims=True)
            loss = -np.log(probs[np.arange(batch_size), y_idx] + 1e-8).mean()
            epoch_loss += float(loss)

            grad_logits = probs
            grad_logits[np.arange(batch_size), y_idx] -= 1.0
            grad_logits /= batch_size
            grad_w2 = h.T @ grad_logits
            grad_h = grad_logits @ w2.T
            grad_h[h <= 0] = 0.0
            grad_w1 = x.T @ grad_h

            w2 -= lr * grad_w2
            w1 -= lr * grad_w1
            if step_delay > 0:
                time.sleep(step_delay)

        print(
            json.dumps({
                "event": "epoch_complete",
                "backend": "numpy-cpu",
                "epoch": epoch,
                "avg_loss": round(epoch_loss / steps_per_epoch, 4),
                "ts": time.time(),
            }),
            flush=True,
        )
    return True


def run_torch_training(epochs: int, steps_per_epoch: int, batch_size: int, dim: int, step_delay: float):
    """Entraînement PyTorch sur CUDA si disponible (data center GPU)."""
    import torch
    import torch.nn as nn

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = nn.Sequential(nn.Linear(dim, dim), nn.ReLU(), nn.Linear(dim, 10)).to(device)
    optimizer = torch.optim.SGD(model.parameters(), lr=1e-2)
    criterion = nn.CrossEntropyLoss()

    for epoch in range(1, epochs + 1):
        epoch_loss = 0.0
        for _ in range(steps_per_epoch):
            if STOP_REQUESTED:
                return False
            x = torch.randn(batch_size, dim, device=device)
            y = torch.randint(0, 10, (batch_size,), device=device)
            optimizer.zero_grad()
            loss = criterion(model(x), y)
            loss.backward()
            optimizer.step()
            epoch_loss += float(loss.item())
            if step_delay > 0:
                time.sleep(step_delay)
        if device.type == "cuda":
            torch.cuda.synchronize()
        print(
            json.dumps({
                "event": "epoch_complete",
                "backend": f"torch-{device.type}",
                "epoch": epoch,
                "avg_loss": round(epoch_loss / steps_per_epoch, 4),
                "ts": time.time(),
            }),
            flush=True,
        )
    return True


def main():
    parser = argparse.ArgumentParser(description="ElasticGPU training workload")
    parser.add_argument("--epochs", type=int, default=int(os.getenv("TRAIN_EPOCHS", "5")))
    parser.add_argument("--steps-per-epoch", type=int, default=int(os.getenv("STEPS_PER_EPOCH", "10")))
    parser.add_argument("--batch-size", type=int, default=int(os.getenv("BATCH_SIZE", "64")))
    parser.add_argument("--dim", type=int, default=int(os.getenv("MODEL_DIM", "256")))
    parser.add_argument("--step-delay", type=float, default=float(os.getenv("STEP_DELAY", "0.2")))
    args = parser.parse_args()

    start = time.time()
    use_torch = False
    try:
        import torch  # noqa: F401
        use_torch = True
    except ImportError:
        use_torch = False

    print(
        json.dumps({
            "event": "training_started",
            "use_torch": use_torch,
            "epochs": args.epochs,
            "job_name": os.getenv("JOB_NAME", "unknown"),
            "ts": start,
        }),
        flush=True,
    )

    if use_torch:
        completed = run_torch_training(args.epochs, args.steps_per_epoch, args.batch_size, args.dim, args.step_delay)
    else:
        completed = run_numpy_training(args.epochs, args.steps_per_epoch, args.batch_size, args.dim, args.step_delay)

    elapsed = round(time.time() - start, 3)
    print(json.dumps({"event": "training_finished", "completed": completed, "duration_sec": elapsed}), flush=True)
    sys.exit(0 if completed else 143)


if __name__ == "__main__":
    main()
