"""
Exécuteur automatisé des scénarios S0 à S5 sur Kubernetes (Docker Compose k3s ou cluster réel).
Collecte les horodatages Kubernetes réels, les préemptions et les métriques Prometheus/DCGM
et enregistre les mesures brutes dans results/raw_runs.csv et results/pod_events.csv.
"""

import argparse
import csv
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml
from kubernetes import client, config

TEAM_NAMESPACES = ["team-datascience", "team-vision", "team-inference"]
GPU_TDP_WATTS = float(os.getenv("GPU_TDP_WATTS", "250"))  # TDP nominal pour estimer l'énergie (kWh)


def parse_k8s_ts(dt_obj):
    if dt_obj is None:
        return None
    if dt_obj.tzinfo is None:
        return dt_obj.replace(tzinfo=timezone.utc)
    return dt_obj


def load_yaml_docs(path: Path):
    with open(path, "r", encoding="utf-8") as fh:
        return [doc for doc in yaml.safe_load_all(fh) if doc]


def apply_manifest(api_client, manifest: dict):
    """Applique un objet Kubernetes (Namespace, ResourceQuota, Pod, Job, Deployment)."""
    kind = manifest["kind"]
    ns = manifest["metadata"].get("namespace", "default")
    core_v1 = client.CoreV1Api(api_client)
    batch_v1 = client.BatchV1Api(api_client)
    apps_v1 = client.AppsV1Api(api_client)

    if kind == "ResourceQuota":
        core_v1.create_namespaced_resource_quota(ns, manifest)
    elif kind == "Pod":
        core_v1.create_namespaced_pod(ns, manifest)
    elif kind == "Job":
        batch_v1.create_namespaced_job(ns, manifest)
    elif kind == "Deployment":
        apps_v1.create_namespaced_deployment(ns, manifest)
    else:
        raise ValueError(f"Kind non supporté dans le benchmark : {kind}")


def cleanup_scenario(api_client, scenario_tag: str):
    """Supprime proprement toutes les ressources créées pour un scénario donné."""
    core_v1 = client.CoreV1Api(api_client)
    batch_v1 = client.BatchV1Api(api_client)
    apps_v1 = client.AppsV1Api(api_client)
    propagation = client.V1DeleteOptions(propagation_policy="Background")

    for ns in TEAM_NAMESPACES:
        for job in batch_v1.list_namespaced_job(ns, label_selector=f"elasticgpu/scenario={scenario_tag}").items:
            batch_v1.delete_namespaced_job(job.metadata.name, ns, body=propagation)
        for dep in apps_v1.list_namespaced_deployment(ns, label_selector=f"elasticgpu/scenario={scenario_tag}").items:
            apps_v1.delete_namespaced_deployment(dep.metadata.name, ns, body=propagation)
        for pod in core_v1.list_namespaced_pod(ns, label_selector=f"elasticgpu/scenario={scenario_tag}").items:
            try:
                core_v1.delete_namespaced_pod(pod.metadata.name, ns)
            except client.exceptions.ApiException:
                pass
        for rq in core_v1.list_namespaced_resource_quota(ns).items:
            if rq.metadata.name == "static-gpu-quota":
                core_v1.delete_namespaced_resource_quota(rq.metadata.name, ns)

    # Attendre la disparition complète des pods du scénario
    deadline = time.time() + 90
    while time.time() < deadline:
        remaining = sum(
            len(core_v1.list_namespaced_pod(ns, label_selector=f"elasticgpu/scenario={scenario_tag}").items)
            for ns in TEAM_NAMESPACES
        )
        if remaining == 0:
            return
        time.sleep(2)


def get_cluster_gpu_capacity(core_v1: client.CoreV1Api) -> float:
    total = 0.0
    for node in core_v1.list_node().items:
        alloc = node.status.allocatable or {}
        if "nvidia.com/gpu" in alloc:
            total += float(alloc["nvidia.com/gpu"])
    return total


def query_dcgm_avg_util(prom_url: str) -> float | None:
    """Interroge Prometheus pour obtenir l'utilisation GPU DCGM réelle si disponible."""
    if not prom_url:
        return None
    try:
        resp = requests.get(f"{prom_url}/api/v1/query", params={"query": "avg(DCGM_FI_DEV_GPU_UTIL)"}, timeout=3)
        data = resp.json()
        res = data.get("data", {}).get("result", [])
        if res:
            return round(float(res[0]["value"][1]), 2)
    except Exception:
        return None
    return None


def pod_gpu_request(pod) -> float:
    annotations = pod.metadata.annotations or {}
    if "gpu-fraction" in annotations:
        return float(annotations["gpu-fraction"])
    for c in pod.spec.containers:
        limits = (c.resources.limits or {}) if c.resources else {}
        if "nvidia.com/gpu" in limits:
            return float(limits["nvidia.com/gpu"])
    return 0.0


def count_preemption_events(core_v1: client.CoreV1Api, start_dt: datetime) -> int:
    count = 0
    for ns in TEAM_NAMESPACES:
        for ev in core_v1.list_namespaced_event(ns).items:
            ev_time = parse_k8s_ts(ev.last_timestamp or ev.event_time or ev.metadata.creation_timestamp)
            if ev_time and ev_time >= start_dt:
                reason = (ev.reason or "").lower()
                msg = (ev.message or "").lower()
                if "preempt" in reason or "preempt" in msg or "evict" in reason:
                    count += 1
    return count


def wait_and_measure(api_client, scenario: str, timeout_sec: int, prom_url: str, cluster_gpus: float, expect_deploy_ready: bool = False):
    core_v1 = client.CoreV1Api(api_client)
    start_ts = time.time()
    start_dt = datetime.now(timezone.utc)
    gpu_time_samples = []

    while time.time() - start_ts < timeout_sec:
        pods = []
        for ns in TEAM_NAMESPACES:
            pods.extend(core_v1.list_namespaced_pod(ns, label_selector=f"elasticgpu/scenario={scenario}").items)

        running_gpu = sum(pod_gpu_request(p) for p in pods if p.status.phase == "Running")
        gpu_time_samples.append(min(running_gpu, cluster_gpus))

        if pods:
            if expect_deploy_ready:
                all_ready = all(
                    p.status.phase == "Running"
                    and any(c.type == "Ready" and c.status == "True" for c in (p.status.conditions or []))
                    for p in pods
                )
                if all_ready and time.time() - start_ts > 15:
                    break
            else:
                non_idle = [p for p in pods if "idle" not in p.metadata.name]
                if non_idle and all(p.status.phase in ("Succeeded", "Failed") for p in non_idle):
                    break
        time.sleep(2)

    elapsed = round(time.time() - start_ts, 2)
    pods = []
    for ns in TEAM_NAMESPACES:
        pods.extend(core_v1.list_namespaced_pod(ns, label_selector=f"elasticgpu/scenario={scenario}").items)

    pod_rows = []
    queue_times = []
    run_durations = []
    completed_jobs = 0

    for p in pods:
        created = parse_k8s_ts(p.metadata.creation_timestamp)
        scheduled = None
        for cond in p.status.conditions or []:
            if cond.type == "PodScheduled" and cond.status == "True":
                scheduled = parse_k8s_ts(cond.last_transition_time)
        c_statuses = p.status.container_statuses or []
        started = None
        finished = None
        if c_statuses and c_statuses[0].state:
            st = c_statuses[0].state
            if st.running:
                started = parse_k8s_ts(st.running.started_at)
            elif st.terminated:
                started = parse_k8s_ts(st.terminated.started_at)
                finished = parse_k8s_ts(st.terminated.finished_at)

        q_time = (scheduled - created).total_seconds() if (scheduled and created) else None
        r_dur = (finished - started).total_seconds() if (finished and started) else None
        if q_time is not None and "idle" not in p.metadata.name:
            queue_times.append(max(0.0, q_time))
        if r_dur is not None and "idle" not in p.metadata.name:
            run_durations.append(max(0.0, r_dur))
        if p.status.phase == "Succeeded" and "idle" not in p.metadata.name:
            completed_jobs += 1

        pod_rows.append({
            "scenario": scenario,
            "namespace": p.metadata.namespace,
            "pod_name": p.metadata.name,
            "phase": p.status.phase,
            "gpu_requested": pod_gpu_request(p),
            "queue_time_sec": round(q_time, 3) if q_time is not None else "",
            "run_duration_sec": round(r_dur, 3) if r_dur is not None else "",
        })

    avg_allocated_gpus = sum(gpu_time_samples) / len(gpu_time_samples) if gpu_time_samples else 0.0
    alloc_util_pct = round((avg_allocated_gpus / cluster_gpus) * 100.0, 2) if cluster_gpus > 0 else 0.0
    dcgm_util_pct = query_dcgm_avg_util(prom_url)
    preemptions = count_preemption_events(core_v1, start_dt)
    throughput_jph = round((completed_jobs / elapsed) * 3600.0, 2) if elapsed > 0 else 0.0
    gpu_hours = round((avg_allocated_gpus * elapsed) / 3600.0, 6)
    est_energy_kwh = round(gpu_hours * (GPU_TDP_WATTS / 1000.0), 6)
    gpu_hours_per_pod = round(gpu_hours / completed_jobs, 6) if completed_jobs > 0 else ""

    run_summary = {
        "scenario": scenario,
        "cluster_gpus": cluster_gpus,
        "makespan_sec": elapsed,
        "avg_queue_time_sec": round(sum(queue_times) / len(queue_times), 3) if queue_times else "",
        "avg_run_duration_sec": round(sum(run_durations) / len(run_durations), 3) if run_durations else "",
        "allocated_gpu_util_pct": alloc_util_pct,
        "dcgm_gpu_util_pct": dcgm_util_pct if dcgm_util_pct is not None else "",
        "preemption_events": preemptions,
        "completed_pods": completed_jobs,
        "throughput_pods_per_hour": throughput_jph,
        "gpu_hours_allocated": gpu_hours,
        "gpu_hours_per_completed_pod": gpu_hours_per_pod,
        "estimated_energy_kwh": est_energy_kwh,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    return run_summary, pod_rows


def run_single_scenario(api_client, manifests_dir: Path, scenario: str, prom_url: str, cluster_gpus: float):
    cleanup_scenario(api_client, scenario)
    expect_deploy_ready = False

    if scenario == "s0":
        for doc in load_yaml_docs(manifests_dir / "s0-static.yaml"):
            try:
                apply_manifest(api_client, doc)
            except client.exceptions.ApiException as exc:
                # Dans S0, ResourceQuota rejette volontairement le 2e job de team-datascience
                print(f"[S0] Rejet attendu par ResourceQuota: {exc.reason}")
        summary, pods = wait_and_measure(api_client, "s0", timeout_sec=60, prom_url=prom_url, cluster_gpus=cluster_gpus)
    elif scenario == "s1":
        for doc in load_yaml_docs(manifests_dir / "s1-overquota.yaml"):
            apply_manifest(api_client, doc)
        summary, pods = wait_and_measure(api_client, "s1", timeout_sec=120, prom_url=prom_url, cluster_gpus=cluster_gpus)
    elif scenario == "s2":
        for doc in load_yaml_docs(manifests_dir / "s2-preemption-phase1.yaml"):
            apply_manifest(api_client, doc)
        time.sleep(8)  # Laisser les fillers occuper les 4 GPU en sur-quota
        for doc in load_yaml_docs(manifests_dir / "s2-preemption-phase2.yaml"):
            apply_manifest(api_client, doc)
        summary, pods = wait_and_measure(api_client, "s2", timeout_sec=150, prom_url=prom_url, cluster_gpus=cluster_gpus)
    elif scenario == "s3":
        expect_deploy_ready = True
        for doc in load_yaml_docs(manifests_dir / "s3-fractional.yaml"):
            apply_manifest(api_client, doc)
        summary, pods = wait_and_measure(api_client, "s3", timeout_sec=90, prom_url=prom_url, cluster_gpus=cluster_gpus, expect_deploy_ready=True)
    elif scenario == "s4":
        for doc in load_yaml_docs(manifests_dir / "s4-mixed.yaml"):
            apply_manifest(api_client, doc)
        summary, pods = wait_and_measure(api_client, "s4", timeout_sec=120, prom_url=prom_url, cluster_gpus=cluster_gpus)
    elif scenario == "s5":
        for doc in load_yaml_docs(manifests_dir / "s5-gang.yaml"):
            apply_manifest(api_client, doc)
        summary, pods = wait_and_measure(api_client, "s5", timeout_sec=150, prom_url=prom_url, cluster_gpus=cluster_gpus)
    else:
        raise ValueError(f"Scénario inconnu : {scenario}")

    cleanup_scenario(api_client, scenario)
    return summary, pods


def main():
    default_manifests = "/manifests/40-scenarios" if Path("/manifests/40-scenarios").exists() else str(Path(__file__).resolve().parents[2] / "manifests" / "40-scenarios")
    default_results = "/results" if Path("/results").exists() else str(Path(__file__).resolve().parents[2] / "results")

    parser = argparse.ArgumentParser(description="Exécute les scénarios S0-S5 et exporte les mesures brutes.")
    parser.add_argument("--kubeconfig", default=os.getenv("KUBECONFIG", ""), help="Chemin kubeconfig")
    parser.add_argument("--manifests-dir", default=default_manifests, help="Dossier des manifests S0-S5")
    parser.add_argument("--results-dir", default=default_results, help="Dossier de sortie CSV")
    parser.add_argument("--prometheus-url", default=os.getenv("PROMETHEUS_URL", ""), help="URL Prometheus")
    parser.add_argument("--scenarios", nargs="+", default=["s0", "s1", "s2", "s3", "s4", "s5"])
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()

    if args.kubeconfig:
        config.load_kube_config(config_file=args.kubeconfig)
    else:
        config.load_kube_config()

    api_client = client.ApiClient()
    core_v1 = client.CoreV1Api(api_client)
    cluster_gpus = get_cluster_gpu_capacity(core_v1)
    if cluster_gpus <= 0:
        raise RuntimeError("Aucun GPU allocatable détecté (nvidia.com/gpu = 0). Vérifier GPU Operator / Fake GPU Operator.")

    manifests_dir = Path(args.manifests_dir)
    results_dir = Path(args.results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)

    raw_rows = []
    all_pod_rows = []

    for sc in args.scenarios:
        for rep in range(1, args.repeats + 1):
            print(f"=== Exécution {sc.upper()} (répétition {rep}/{args.repeats}) ===")
            summary, pods = run_single_scenario(api_client, manifests_dir, sc, args.prometheus_url, cluster_gpus)
            summary["repeat"] = rep
            for p in pods:
                p["repeat"] = rep
            raw_rows.append(summary)
            all_pod_rows.extend(pods)
            print(f"    -> util={summary['allocated_gpu_util_pct']}%, queue={summary['avg_queue_time_sec']}s, preemptions={summary['preemption_events']}")

    if raw_rows:
        raw_path = results_dir / "raw_runs.csv"
        with open(raw_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(raw_rows[0].keys()))
            writer.writeheader()
            writer.writerows(raw_rows)
        print(f"Mesures brutes écrites dans {raw_path}")

    if all_pod_rows:
        pod_path = results_dir / "pod_events.csv"
        with open(pod_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(all_pod_rows[0].keys()))
            writer.writeheader()
            writer.writerows(all_pod_rows)
        print(f"Détails des pods écrits dans {pod_path}")


if __name__ == "__main__":
    main()
