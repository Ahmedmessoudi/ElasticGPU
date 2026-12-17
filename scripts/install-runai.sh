#!/usr/bin/env bash
# Installation reproductible de NVIDIA KAI Scheduler (ordonnanceur open source issu de Run:ai).
# Référence officielle : https://github.com/NVIDIA/KAI-Scheduler
# Pourquoi : KAI Scheduler apporte les Queues hiérarchiques, quotas garantis,
# over-quota, préemption, gpu-fraction et gang scheduling (PodGroup) sans licence.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

NAMESPACE="${KAI_NAMESPACE:-kai-scheduler}"
KAI_VERSION="${KAI_VERSION:-}" # Optionnel : ex. v0.17.0 (vide = dernière version publiée)
GPU_SHARING_MODE="${GPU_SHARING_MODE:-NonMemoryEnforced}" # NonMemoryEnforced | HamiCore | NvFractions | Disabled
VALUES_FILE="${REPO_ROOT}/manifests/20-runai/kai-scheduler-values.yaml"

CHART_REF="oci://ghcr.io/kai-scheduler/kai-scheduler/kai-scheduler"

HELM_ARGS=(
  upgrade --install kai-scheduler "${CHART_REF}"
  --namespace "${NAMESPACE}"
  --create-namespace
  -f "${VALUES_FILE}"
  --set "global.gpuSharingMode=${GPU_SHARING_MODE}"
  --wait --timeout 5m
)

if [[ -n "${KAI_VERSION}" ]]; then
  HELM_ARGS+=(--version "${KAI_VERSION}")
fi

echo "[KAI Scheduler] Installation via Helm (${CHART_REF}, gpuSharingMode=${GPU_SHARING_MODE})..."
helm "${HELM_ARGS[@]}"

echo "[KAI Scheduler] Attente du webhook queue-controller..."
TRIES=0
until kubectl get endpoints -n "${NAMESPACE}" queue-controller -o jsonpath='{.subsets[0].addresses[0].ip}' 2>/dev/null | grep -qE '[0-9]'; do
  TRIES=$((TRIES + 1))
  if [[ "$TRIES" -ge 40 ]]; then
    echo "[KAI Scheduler] Attention : endpoint queue-controller non prêt après attente." >&2
    break
  fi
  sleep 3
done

echo "[KAI Scheduler] Pods actifs dans '${NAMESPACE}' :"
kubectl get pods -n "${NAMESPACE}"

echo "[KAI Scheduler] Queues existantes :"
kubectl get queues.scheduling.run.ai -A || true
