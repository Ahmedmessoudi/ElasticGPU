#!/usr/bin/env bash
# Installation reproductible de l'opérateur GPU (mode réel ou simulé).
# Pourquoi : sur le data center de la faculté, le NVIDIA GPU Operator installe
# drivers, container toolkit, device plugin et DCGM exporter. En local/CPU,
# fake-gpu-operator simule N GPU afin de tester l'ordonnancement KAI Scheduler.

set -euo pipefail

MODE="${MODE:-real}" # "real" (NVIDIA GPU Operator) ou "fake" (Fake GPU Operator)
NAMESPACE="${GPU_OPERATOR_NAMESPACE:-gpu-operator}"
SIMULATED_GPU_COUNT="${SIMULATED_GPU_COUNT:-4}"
SIMULATED_GPU_PRODUCT="${SIMULATED_GPU_PRODUCT:-NVIDIA-A100-80GB}"

if [[ "$MODE" == "real" ]]; then
  echo "[GPU Operator] Ajout du dépôt Helm NVIDIA..."
  helm repo add nvidia https://helm.ngc.nvidia.com/nvidia >/dev/null 2>&1 || true
  helm repo update

  # Définir DRIVER_ENABLED=false si les drivers NVIDIA sont déjà installés sur les hôtes du data center.
  DRIVER_ENABLED="${DRIVER_ENABLED:-true}"

  echo "[GPU Operator] Installation/mise à jour dans le namespace '${NAMESPACE}' (driver.enabled=${DRIVER_ENABLED})..."
  helm upgrade --install gpu-operator nvidia/gpu-operator \
    --namespace "${NAMESPACE}" \
    --create-namespace \
    --set "driver.enabled=${DRIVER_ENABLED}" \
    --set dcgmExporter.enabled=true \
    --wait --timeout 10m

elif [[ "$MODE" == "fake" ]]; then
  echo "[Fake GPU Operator] Labellisation des nœuds worker pour simulation (${SIMULATED_GPU_COUNT}x ${SIMULATED_GPU_PRODUCT})..."
  WORKER_NODES=$(kubectl get nodes --selector='!node-role.kubernetes.io/control-plane' -o jsonpath='{.items[*].metadata.name}')
  if [[ -z "$WORKER_NODES" ]]; then
    WORKER_NODES=$(kubectl get nodes -o jsonpath='{.items[0].metadata.name}')
  fi
  for node in $WORKER_NODES; do
    kubectl label node "$node" run.ai/simulated-gpu-node-pool=default --overwrite
  done

  if kubectl get runtimeclass nvidia >/dev/null 2>&1; then
    CURRENT_HANDLER=$(kubectl get runtimeclass nvidia -o jsonpath='{.handler}' 2>/dev/null || echo "")
    if [[ "${CURRENT_HANDLER}" != "runc" ]]; then
      echo "[Fake GPU Operator] Suppression de la RuntimeClass 'nvidia' préexistante (handler='${CURRENT_HANDLER}')..."
      kubectl delete runtimeclass nvidia --ignore-not-found
    fi
  fi

  echo "[Fake GPU Operator] Installation/mise à jour via chart OCI officiel..."
  helm upgrade --install gpu-operator \
    oci://ghcr.io/run-ai/fake-gpu-operator/fake-gpu-operator \
    --namespace "${NAMESPACE}" \
    --create-namespace \
    --set "topology.nodePools.default.gpuCount=${SIMULATED_GPU_COUNT}" \
    --set "topology.nodePools.default.gpuProduct=${SIMULATED_GPU_PRODUCT}" \
    --set statusUpdater.nodeResourceTopology.enabled=true \
    --wait --timeout 5m
else
  echo "Erreur : MODE doit être 'real' ou 'fake' (reçu: '${MODE}')." >&2
  exit 1
fi

echo "[Vérification] Capacité nvidia.com/gpu détectée sur les nœuds :"
kubectl get nodes -o custom-columns='NAME:.metadata.name,GPUS:.status.allocatable.nvidia\.com/gpu'
