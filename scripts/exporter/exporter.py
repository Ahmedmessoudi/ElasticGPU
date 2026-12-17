"""
Exportateur Prometheus léger pour ElasticGPU.
Interroge l'API Kubernetes (état k3s, nœuds GPU, pods classés par catégorie,
queues KAI Scheduler scheduling.run.ai/v2) et expose les métriques sur :9108/metrics.
"""

import os
import time
from pathlib import Path

from kubernetes import client, config
from prometheus_client import Gauge, start_http_server

TEAM_NAMESPACES = ["team-datascience", "team-vision", "team-inference", "gpu-test"]

K3S_API_UP = Gauge(
    "elasticgpu_k3s_api_up",
    "État de joignabilité de l'API k3s (1=UP, 0=DOWN)",
)
K3S_NODE_READY = Gauge(
    "elasticgpu_k3s_node_ready",
    "État Ready des nœuds k3s (1=Ready, 0=NotReady)",
    ["node", "role"],
)
GPU_ALLOCATABLE = Gauge(
    "elasticgpu_cluster_gpus_allocatable",
    "Nombre de GPU allocatables par nœud GPU et modèle",
    ["node", "product"],
)
CLUSTER_ALLOC_PCT = Gauge(
    "elasticgpu_cluster_gpu_allocation_pct",
    "Pourcentage de GPU alloués aux pods Running sur le cluster",
)
QUEUE_QUOTA = Gauge(
    "elasticgpu_queue_gpu_quota",
    "Quota garanti de GPU configuré pour la queue KAI",
    ["queue"],
)
QUEUE_ALLOCATED = Gauge(
    "elasticgpu_queue_gpu_allocated",
    "Somme des GPU (entiers + fractions) alloués aux pods Running par queue",
    ["queue"],
)
POD_COUNT = Gauge(
    "elasticgpu_pod_count",
    "Nombre de pods par namespace équipe et phase",
    ["namespace", "phase"],
)
POD_CATEGORY_COUNT = Gauge(
    "elasticgpu_pod_category_count",
    "Nombre de pods par catégorie fonctionnelle et phase",
    ["category", "phase"],
)
WORKLOAD_POD_GPU = Gauge(
    "elasticgpu_workload_pod_gpu",
    "GPU demandés par pod applicatif (avec catégorie, queue et phase)",
    ["namespace", "pod", "category", "phase", "queue"],
)


def pod_gpu_request(pod) -> float:
    annotations = pod.metadata.annotations or {}
    if "gpu-fraction" in annotations:
        try:
            return float(annotations["gpu-fraction"])
        except ValueError:
            pass
    for c in pod.spec.containers:
        limits = (c.resources.limits or {}) if c.resources else {}
        if "nvidia.com/gpu" in limits:
            try:
                return float(limits["nvidia.com/gpu"])
            except ValueError:
                pass
    return 0.0


def classify_pod(pod) -> str:
    """Classe chaque pod dans une catégorie claire (infra vs workloads IA)."""
    ns = pod.metadata.namespace or ""
    if ns == "kube-system":
        return "system-k3s"
    if ns == "gpu-operator":
        return "gpu-operator"
    if ns == "kai-scheduler":
        return "kai-scheduler"

    name = (pod.metadata.name or "").lower()
    labels = pod.metadata.labels or {}
    annotations = pod.metadata.annotations or {}
    wl = labels.get("elasticgpu/workload", "").lower()

    if wl == "notebook" or "notebook" in name:
        return "notebook"
    if wl == "inference" or "inference" in name or "gpu-fraction" in annotations:
        return "inference"
    if wl == "training" or any(
        k in name for k in ("train", "job", "filler", "blocker", "distributed", "reclaim", "idle", "gpu-test")
    ):
        return "training"
    return "workload-other"


def node_role(node) -> str:
    labels = node.metadata.labels or {}
    if "node-role.kubernetes.io/control-plane" in labels or "node-role.kubernetes.io/master" in labels:
        return "control-plane"
    return "worker"


def wait_for_kubeconfig(src_path: Path, dst_path: Path, rewrite_host: str):
    while not src_path.exists() or src_path.stat().st_size == 0:
        print(f"[exporter] Attente de {src_path}...", flush=True)
        time.sleep(3)
    raw = src_path.read_text(encoding="utf-8")
    if rewrite_host:
        raw = raw.replace("127.0.0.1", rewrite_host)
    dst_path.write_text(raw, encoding="utf-8")


def collect_once(core_v1: client.CoreV1Api, custom_api: client.CustomObjectsApi):
    # 1. État des nœuds k3s et capacité GPU
    K3S_NODE_READY.clear()
    GPU_ALLOCATABLE.clear()
    total_gpus = 0.0
    for node in core_v1.list_node().items:
        ready = 0
        for cond in node.status.conditions or []:
            if cond.type == "Ready" and cond.status == "True":
                ready = 1
                break
        K3S_NODE_READY.labels(node=node.metadata.name, role=node_role(node)).set(ready)

        alloc = node.status.allocatable or {}
        gpus = float(alloc.get("nvidia.com/gpu", 0) or 0)
        if gpus > 0:
            product = (node.metadata.labels or {}).get("nvidia.com/gpu.product", "unknown")
            GPU_ALLOCATABLE.labels(node=node.metadata.name, product=product).set(gpus)
            total_gpus += gpus

    # 2. Quotas KAI Scheduler (scheduling.run.ai/v2)
    known_queues = set()
    QUEUE_QUOTA.clear()
    try:
        queues = custom_api.list_cluster_custom_object("scheduling.run.ai", "v2", "queues")
        for q in queues.get("items") or []:
            qname = (q.get("metadata") or {}).get("name", "")
            if not qname or qname == "department-ai":
                continue
            gpu_spec = ((q.get("spec") or {}).get("resources") or {}).get("gpu") or {}
            quota = float(gpu_spec.get("quota", 0) or 0)
            QUEUE_QUOTA.labels(queue=qname).set(quota)
            known_queues.add(qname)
    except client.exceptions.ApiException:
        pass

    # 3. Tous les pods du cluster : séparation par catégorie + détails des workloads
    POD_COUNT.clear()
    POD_CATEGORY_COUNT.clear()
    WORKLOAD_POD_GPU.clear()
    QUEUE_ALLOCATED.clear()

    queue_alloc_map = {q: 0.0 for q in known_queues}
    category_phase_counts = {}
    ns_phase_counts = {ns: {"Pending": 0, "Running": 0, "Succeeded": 0, "Failed": 0} for ns in TEAM_NAMESPACES}
    total_allocated_gpus = 0.0

    for p in core_v1.list_pod_for_all_namespaces().items:
        ns = p.metadata.namespace or "default"
        phase = p.status.phase or "Unknown"
        category = classify_pod(p)
        category_phase_counts[(category, phase)] = category_phase_counts.get((category, phase), 0) + 1

        if ns in ns_phase_counts:
            ns_phase_counts[ns][phase] = ns_phase_counts[ns].get(phase, 0) + 1
            gpu_req = pod_gpu_request(p)
            q_label = (p.metadata.labels or {}).get("kai.scheduler/queue", ns)
            WORKLOAD_POD_GPU.labels(
                namespace=ns,
                pod=p.metadata.name,
                category=category,
                phase=phase,
                queue=q_label,
            ).set(gpu_req)

            if phase == "Running" and gpu_req > 0:
                total_allocated_gpus += gpu_req
                queue_alloc_map[q_label] = queue_alloc_map.get(q_label, 0.0) + gpu_req

    for (cat, ph), cnt in category_phase_counts.items():
        POD_CATEGORY_COUNT.labels(category=cat, phase=ph).set(cnt)

    for ns, phases in ns_phase_counts.items():
        for ph, cnt in phases.items():
            POD_COUNT.labels(namespace=ns, phase=ph).set(cnt)

    for qname, val in queue_alloc_map.items():
        QUEUE_ALLOCATED.labels(queue=qname).set(round(val, 4))

    alloc_pct = min(100.0, (total_allocated_gpus / total_gpus) * 100.0) if total_gpus > 0 else 0.0
    CLUSTER_ALLOC_PCT.set(round(alloc_pct, 2))
    K3S_API_UP.set(1)


def main():
    port = int(os.getenv("EXPORTER_PORT", "9108"))
    interval = int(os.getenv("SCRAPE_INTERVAL_SEC", "5"))
    src_kube = Path(os.getenv("SOURCE_KUBECONFIG", "/kube/kubeconfig.yaml"))
    dst_kube = Path("/tmp/kubeconfig.yaml")
    rewrite_host = os.getenv("REWRITE_K8S_HOST", "k3s-server")

    start_http_server(port)
    print(f"[exporter] Serveur Prometheus démarré sur :{port}/metrics", flush=True)

    wait_for_kubeconfig(src_kube, dst_kube, rewrite_host)
    config.load_kube_config(config_file=str(dst_kube))
    core_v1 = client.CoreV1Api()
    custom_api = client.CustomObjectsApi()

    while True:
        try:
            collect_once(core_v1, custom_api)
        except Exception as exc:
            K3S_API_UP.set(0)
            print(f"[exporter] Erreur de collecte (nouvel essai dans {interval}s) : {exc}", flush=True)
            if src_kube.exists():
                wait_for_kubeconfig(src_kube, dst_kube, rewrite_host)
                config.load_kube_config(config_file=str(dst_kube))
                core_v1 = client.CoreV1Api()
                custom_api = client.CustomObjectsApi()
        time.sleep(interval)


if __name__ == "__main__":
    main()
