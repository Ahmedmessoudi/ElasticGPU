"""
Générateur portable des manifests de queues et de scénarios (S0-S5).
Permet d'adapter automatiquement ElasticGPU à n'importe quel fournisseur
(1, 2, 4, 8+ GPU ; image locale légère ou image PyTorch CUDA poussée sur un registry).

Utilise uniquement la bibliothèque standard Python (aucune dépendance externe requise).

Exemples :
  python scripts/configure_cluster.py --gpus 4
  python scripts/configure_cluster.py --gpus 8 --image registry.faculte.edu/ml/elasticgpu-training:gpu --cuda-workload
"""

import argparse
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def compute_quotas(total_gpus: int) -> tuple[int, int, int]:
    """Calcule une répartition équilibrée (datascience, vision, inference) pour N GPU."""
    if total_gpus <= 1:
        return (1, 0, 0)
    if total_gpus == 2:
        return (1, 1, 0)
    inf_quota = max(1, total_gpus // 4)
    vision_quota = max(1, total_gpus // 4)
    ds_quota = total_gpus - inf_quota - vision_quota
    return (ds_quota, vision_quota, inf_quota)


def render_queues(total_gpus: int) -> str:
    ds_q, vis_q, inf_q = compute_quotas(total_gpus)
    cpu_total = total_gpus * 2000
    mem_total = total_gpus * 4096
    return f"""# Généré automatiquement par scripts/configure_cluster.py (--gpus {total_gpus})
# Hiérarchie de Queues KAI Scheduler (API scheduling.run.ai/v2)
apiVersion: scheduling.run.ai/v2
kind: Queue
metadata:
  name: department-ai
spec:
  displayName: "Département IA (Parent)"
  resources:
    gpu:
      quota: {total_gpus}
      limit: -1
      overQuotaWeight: 1
    cpu:
      quota: {cpu_total}
      limit: -1
      overQuotaWeight: 1
    memory:
      quota: {mem_total}
      limit: -1
      overQuotaWeight: 1
---
apiVersion: scheduling.run.ai/v2
kind: Queue
metadata:
  name: team-datascience
spec:
  displayName: "Équipe Data Science"
  parentQueue: department-ai
  priority: 100
  resources:
    gpu:
      quota: {ds_q}
      limit: -1
      overQuotaWeight: 2
    cpu:
      quota: {max(1000, ds_q * 2000)}
      limit: -1
      overQuotaWeight: 2
    memory:
      quota: {max(2048, ds_q * 4096)}
      limit: -1
      overQuotaWeight: 2
---
apiVersion: scheduling.run.ai/v2
kind: Queue
metadata:
  name: team-vision
spec:
  displayName: "Équipe Vision"
  parentQueue: department-ai
  priority: 100
  resources:
    gpu:
      quota: {vis_q}
      limit: -1
      overQuotaWeight: 1
    cpu:
      quota: {max(1000, vis_q * 2000)}
      limit: -1
      overQuotaWeight: 1
    memory:
      quota: {max(2048, vis_q * 4096)}
      limit: -1
      overQuotaWeight: 1
---
apiVersion: scheduling.run.ai/v2
kind: Queue
metadata:
  name: team-inference
spec:
  displayName: "Équipe Inférence & Notebooks"
  parentQueue: department-ai
  priority: 100
  resources:
    gpu:
      quota: {inf_q}
      limit: -1
      overQuotaWeight: 1
    cpu:
      quota: {max(1000, inf_q * 2000)}
      limit: -1
      overQuotaWeight: 1
    memory:
      quota: {max(2048, inf_q * 4096)}
      limit: -1
      overQuotaWeight: 1
"""


def cmd_block(seconds: int, label: str, cuda_workload: bool) -> str:
    if cuda_workload:
        epochs = max(2, seconds // 5)
        return f'          command: ["python", "-u", "train.py", "--epochs", "{epochs}", "--steps-per-epoch", "20", "--step-delay", "0.2"]'
    return f'          command: ["python", "-c", "import time; print(\'{label}\'); time.sleep({seconds})"]'


def render_s0(total_gpus: int, image: str, cuda_workload: bool) -> str:
    idle_inf = ""
    if total_gpus >= 3:
        idle_inf = f"""---
apiVersion: v1
kind: Pod
metadata:
  name: s0-inference-idle
  namespace: team-inference
  labels:
    elasticgpu/scenario: s0
spec:
  restartPolicy: Never
  containers:
    - name: idle
      image: {image}
{cmd_block(60, "s0-inference-idle", False)}
      resources:
        limits:
          nvidia.com/gpu: 1
"""
    return f"""# Généré automatiquement par scripts/configure_cluster.py (--gpus {total_gpus})
# Scénario S0 : Allocation statique (référence sans mutualisation)
apiVersion: v1
kind: ResourceQuota
metadata:
  name: static-gpu-quota
  namespace: team-datascience
spec:
  hard:
    requests.nvidia.com/gpu: "1"
    limits.nvidia.com/gpu: "1"
---
apiVersion: v1
kind: ResourceQuota
metadata:
  name: static-gpu-quota
  namespace: team-vision
spec:
  hard:
    requests.nvidia.com/gpu: "1"
    limits.nvidia.com/gpu: "1"
---
apiVersion: v1
kind: ResourceQuota
metadata:
  name: static-gpu-quota
  namespace: team-inference
spec:
  hard:
    requests.nvidia.com/gpu: "1"
    limits.nvidia.com/gpu: "1"
---
apiVersion: v1
kind: Pod
metadata:
  name: s0-vision-idle
  namespace: team-vision
  labels:
    elasticgpu/scenario: s0
spec:
  restartPolicy: Never
  containers:
    - name: idle
      image: {image}
{cmd_block(60, "s0-vision-idle", False)}
      resources:
        limits:
          nvidia.com/gpu: 1
{idle_inf}---
apiVersion: batch/v1
kind: Job
metadata:
  name: s0-ds-job-1
  namespace: team-datascience
  labels:
    elasticgpu/scenario: s0
spec:
  template:
    metadata:
      labels:
        elasticgpu/scenario: s0
    spec:
      restartPolicy: Never
      containers:
        - name: train
          image: {image}
{cmd_block(15, "s0-ds-job-1", cuda_workload)}
          resources:
            limits:
              nvidia.com/gpu: 1
---
apiVersion: batch/v1
kind: Job
metadata:
  name: s0-ds-job-2
  namespace: team-datascience
  labels:
    elasticgpu/scenario: s0
spec:
  template:
    metadata:
      labels:
        elasticgpu/scenario: s0
    spec:
      restartPolicy: Never
      containers:
        - name: train
          image: {image}
{cmd_block(15, "s0-ds-job-2", cuda_workload)}
          resources:
            limits:
              nvidia.com/gpu: 1
"""


def render_s1(total_gpus: int, image: str, cuda_workload: bool) -> str:
    jobs = []
    for idx in range(1, total_gpus + 1):
        jobs.append(f"""apiVersion: batch/v1
kind: Job
metadata:
  name: s1-ds-job-{idx}
  namespace: team-datascience
  labels:
    elasticgpu/scenario: s1
spec:
  template:
    metadata:
      labels:
        kai.scheduler/queue: team-datascience
        elasticgpu/scenario: s1
    spec:
      schedulerName: kai-scheduler
      priorityClassName: elasticgpu-preemptible
      restartPolicy: Never
      containers:
        - name: train
          image: {image}
{cmd_block(15, f"s1-ds-job-{idx}", cuda_workload)}
          resources:
            limits:
              nvidia.com/gpu: 1""")
    header = f"# Généré automatiquement par scripts/configure_cluster.py (--gpus {total_gpus})\n# Scénario S1 : Quotas + Sur-quota dynamique\n"
    return header + "\n---\n".join(jobs) + "\n"


def render_s2_phase1(total_gpus: int, image: str, cuda_workload: bool) -> str:
    return f"""# Généré automatiquement par scripts/configure_cluster.py (--gpus {total_gpus})
# Scénario S2 Phase 1 : Remplissage complet du cluster en sur-quota préemptible
apiVersion: batch/v1
kind: Job
metadata:
  name: s2-filler
  namespace: team-datascience
  labels:
    elasticgpu/scenario: s2
    elasticgpu/phase: filler
spec:
  parallelism: {total_gpus}
  completions: {total_gpus}
  template:
    metadata:
      labels:
        kai.scheduler/queue: team-datascience
        elasticgpu/scenario: s2
        elasticgpu/phase: filler
    spec:
      schedulerName: kai-scheduler
      priorityClassName: elasticgpu-preemptible
      restartPolicy: OnFailure
      containers:
        - name: filler
          image: {image}
{cmd_block(45, "s2-filler", cuda_workload)}
          resources:
            limits:
              nvidia.com/gpu: 1
"""


def render_s2_phase2(image: str, cuda_workload: bool) -> str:
    return f"""# Généré automatiquement par scripts/configure_cluster.py
# Scénario S2 Phase 2 : Réclamation du quota garanti par team-vision
apiVersion: batch/v1
kind: Job
metadata:
  name: s2-vision-reclaim
  namespace: team-vision
  labels:
    elasticgpu/scenario: s2
    elasticgpu/phase: reclaim
spec:
  template:
    metadata:
      labels:
        kai.scheduler/queue: team-vision
        elasticgpu/scenario: s2
        elasticgpu/phase: reclaim
    spec:
      schedulerName: kai-scheduler
      priorityClassName: elasticgpu-guaranteed
      restartPolicy: Never
      containers:
        - name: vision-train
          image: {image}
{cmd_block(15, "s2-vision-reclaim", cuda_workload)}
          resources:
            limits:
              nvidia.com/gpu: 1
"""


def render_s3(image: str) -> str:
    return f"""# Généré automatiquement par scripts/configure_cluster.py
# Scénario S3 : GPU fractionnaire (4 services d'inférence sur 1 GPU)
apiVersion: apps/v1
kind: Deployment
metadata:
  name: s3-inference-fractional
  namespace: team-inference
  labels:
    elasticgpu/scenario: s3
spec:
  replicas: 4
  selector:
    matchLabels:
      app: s3-inference-fractional
  template:
    metadata:
      labels:
        app: s3-inference-fractional
        kai.scheduler/queue: team-inference
        elasticgpu/scenario: s3
      annotations:
        gpu-fraction: "0.25"
    spec:
      schedulerName: kai-scheduler
      priorityClassName: elasticgpu-guaranteed
      containers:
        - name: inference
          image: {image}
{cmd_block(30, "fractional-0.25-ready", False)}
          resources:
            limits:
              nvidia.com/gpu: 1
"""


def render_s4(total_gpus: int, image: str, cuda_workload: bool) -> str:
    ds_q, _, _ = compute_quotas(total_gpus)
    return f"""# Généré automatiquement par scripts/configure_cluster.py (--gpus {total_gpus})
# Scénario S4 : Charge mixte simultanée
apiVersion: batch/v1
kind: Job
metadata:
  name: s4-ds-train
  namespace: team-datascience
  labels:
    elasticgpu/scenario: s4
spec:
  parallelism: {ds_q}
  completions: {ds_q}
  template:
    metadata:
      labels:
        kai.scheduler/queue: team-datascience
        elasticgpu/scenario: s4
    spec:
      schedulerName: kai-scheduler
      priorityClassName: elasticgpu-preemptible
      restartPolicy: Never
      containers:
        - name: train
          image: {image}
{cmd_block(20, "s4-ds-train", cuda_workload)}
          resources:
            limits:
              nvidia.com/gpu: 1
---
apiVersion: batch/v1
kind: Job
metadata:
  name: s4-vision-train
  namespace: team-vision
  labels:
    elasticgpu/scenario: s4
spec:
  template:
    metadata:
      labels:
        kai.scheduler/queue: team-vision
        elasticgpu/scenario: s4
    spec:
      schedulerName: kai-scheduler
      priorityClassName: elasticgpu-preemptible
      restartPolicy: Never
      containers:
        - name: vision
          image: {image}
{cmd_block(20, "s4-vision-train", cuda_workload)}
          resources:
            limits:
              nvidia.com/gpu: 1
---
apiVersion: v1
kind: Pod
metadata:
  name: s4-inference-frac-1
  namespace: team-inference
  labels:
    kai.scheduler/queue: team-inference
    elasticgpu/scenario: s4
  annotations:
    gpu-fraction: "0.5"
spec:
  schedulerName: kai-scheduler
  priorityClassName: elasticgpu-guaranteed
  restartPolicy: Never
  containers:
    - name: inference
      image: {image}
{cmd_block(20, "s4-inference-frac-1", False)}
      resources:
        limits:
          nvidia.com/gpu: 1
---
apiVersion: v1
kind: Pod
metadata:
  name: s4-notebook-frac-2
  namespace: team-inference
  labels:
    kai.scheduler/queue: team-inference
    elasticgpu/scenario: s4
  annotations:
    gpu-fraction: "0.5"
spec:
  schedulerName: kai-scheduler
  priorityClassName: elasticgpu-guaranteed
  restartPolicy: Never
  containers:
    - name: notebook
      image: {image}
{cmd_block(20, "s4-notebook-frac-2", False)}
      resources:
        limits:
          nvidia.com/gpu: 1
"""


def render_s5(total_gpus: int, image: str, cuda_workload: bool) -> str:
    blocker_count = max(1, total_gpus - 1)
    gang_size = min(2, total_gpus)
    return f"""# Généré automatiquement par scripts/configure_cluster.py (--gpus {total_gpus})
# Scénario S5 : Gang scheduling (attente atomique de {gang_size} GPU)
apiVersion: batch/v1
kind: Job
metadata:
  name: s5-blocker
  namespace: team-vision
  labels:
    elasticgpu/scenario: s5
spec:
  parallelism: {blocker_count}
  completions: {blocker_count}
  template:
    metadata:
      labels:
        kai.scheduler/queue: team-vision
        elasticgpu/scenario: s5
    spec:
      schedulerName: kai-scheduler
      priorityClassName: elasticgpu-preemptible
      restartPolicy: Never
      containers:
        - name: blocker
          image: {image}
{cmd_block(15, "s5-blocker", cuda_workload)}
          resources:
            limits:
              nvidia.com/gpu: 1
---
apiVersion: batch/v1
kind: Job
metadata:
  name: s5-distributed
  namespace: team-datascience
  labels:
    elasticgpu/scenario: s5
spec:
  parallelism: {gang_size}
  completions: {gang_size}
  template:
    metadata:
      labels:
        kai.scheduler/queue: team-datascience
        elasticgpu/scenario: s5
    spec:
      schedulerName: kai-scheduler
      priorityClassName: elasticgpu-guaranteed
      restartPolicy: Never
      containers:
        - name: worker
          image: {image}
{cmd_block(10, "s5-distributed", cuda_workload)}
          resources:
            limits:
              nvidia.com/gpu: 1
"""


def main():
    parser = argparse.ArgumentParser(description="Adapte les queues et scénarios S0-S5 au nombre de GPU du fournisseur.")
    parser.add_argument("--gpus", type=int, default=4, help="Nombre total de GPU du cluster cible (ex. 2, 4, 8)")
    parser.add_argument("--image", default="python:3.11-slim", help="Image conteneur pour les pods de test")
    parser.add_argument("--cuda-workload", action="store_true", help="Utilise train.py (image workloads/training/Dockerfile.gpu)")
    args = parser.parse_args()

    if args.gpus < 1:
        raise ValueError("--gpus doit être >= 1")

    queues_path = REPO_ROOT / "manifests" / "30-projects" / "queues.yaml"
    sc_dir = REPO_ROOT / "manifests" / "40-scenarios"
    sc_dir.mkdir(parents=True, exist_ok=True)

    queues_path.write_text(render_queues(args.gpus), encoding="utf-8")
    (sc_dir / "s0-static.yaml").write_text(render_s0(args.gpus, args.image, args.cuda_workload), encoding="utf-8")
    (sc_dir / "s1-overquota.yaml").write_text(render_s1(args.gpus, args.image, args.cuda_workload), encoding="utf-8")
    (sc_dir / "s2-preemption-phase1.yaml").write_text(render_s2_phase1(args.gpus, args.image, args.cuda_workload), encoding="utf-8")
    (sc_dir / "s2-preemption-phase2.yaml").write_text(render_s2_phase2(args.image, args.cuda_workload), encoding="utf-8")
    (sc_dir / "s3-fractional.yaml").write_text(render_s3(args.image), encoding="utf-8")
    (sc_dir / "s4-mixed.yaml").write_text(render_s4(args.gpus, args.image, args.cuda_workload), encoding="utf-8")
    (sc_dir / "s5-gang.yaml").write_text(render_s5(args.gpus, args.image, args.cuda_workload), encoding="utf-8")

    ds_q, vis_q, inf_q = compute_quotas(args.gpus)
    print(f"Manifests générés pour {args.gpus} GPU (quotas: DS={ds_q}, Vision={vis_q}, Inference={inf_q}) avec image={args.image}")
    if args.gpus < 2:
        print("Attention : avec 1 GPU, S3 (fractionnaire) fonctionne pleinement, mais S0/S2/S5 nécessitent >= 2 GPU.")


if __name__ == "__main__":
    main()
