#!/bin/sh
# Script de bootstrap exécuté par le conteneur 'bootstrap' dans docker-compose.yml.
# Supporte 1 pool homogène (par défaut) ou 2 pools hétérogènes si k3s-gpu-worker-secondary est actif.

set -eu

echo "[bootstrap] Attente du kubeconfig généré par k3s-server..."
while [ ! -s /kube/kubeconfig.yaml ]; do
  sleep 2
done

# Remplace 127.0.0.1 par le nom DNS du service Docker 'k3s-server'
sed 's|127.0.0.1|k3s-server|g' /kube/kubeconfig.yaml > /tmp/kubeconfig.yaml
chmod 600 /tmp/kubeconfig.yaml
export KUBECONFIG=/tmp/kubeconfig.yaml

echo "[bootstrap] Attente que k3s-gpu-worker rejoigne le cluster et soit Ready..."
until kubectl get node k3s-gpu-worker >/dev/null 2>&1; do
  sleep 3
done
kubectl wait --for=condition=Ready node/k3s-gpu-worker --timeout=180s
kubectl label node k3s-gpu-worker run.ai/simulated-gpu-node-pool=default --overwrite

EXTRA_POOL_ARGS=""
if kubectl get node k3s-gpu-worker-secondary >/dev/null 2>&1; then
  echo "[bootstrap] Nœud secondaire détecté : configuration hétérogène (${GPU_COUNT_SECONDARY:-2}x ${GPU_PRODUCT_SECONDARY:-Tesla-T4})..."
  kubectl wait --for=condition=Ready node/k3s-gpu-worker-secondary --timeout=180s
  kubectl label node k3s-gpu-worker-secondary run.ai/simulated-gpu-node-pool=secondary --overwrite
  EXTRA_POOL_ARGS="--set topology.nodePools.secondary.gpuCount=${GPU_COUNT_SECONDARY:-2} --set topology.nodePools.secondary.gpuProduct=${GPU_PRODUCT_SECONDARY:-Tesla-T4}"
fi

# k3s crée parfois une RuntimeClass 'nvidia' avec un autre handler (champ immuable) :
# si son handler n'est pas 'runc', on la supprime avant l'installation pour que fake-gpu-operator crée la sienne.
if kubectl get runtimeclass nvidia >/dev/null 2>&1; then
  CURRENT_HANDLER=$(kubectl get runtimeclass nvidia -o jsonpath='{.handler}' 2>/dev/null || echo "")
  if [ "${CURRENT_HANDLER}" != "runc" ]; then
    echo "[bootstrap] Suppression de la RuntimeClass 'nvidia' préexistante (handler='${CURRENT_HANDLER}')..."
    kubectl delete runtimeclass nvidia --ignore-not-found
  fi
fi

echo "[bootstrap] Installation de Fake GPU Operator (pool principal: ${GPU_COUNT:-4}x ${GPU_PRODUCT:-NVIDIA-A100-80GB})..."
# shellcheck disable=SC2086
helm upgrade --install gpu-operator \
  oci://ghcr.io/run-ai/fake-gpu-operator/fake-gpu-operator \
  --namespace gpu-operator \
  --create-namespace \
  --set "topology.nodePools.default.gpuCount=${GPU_COUNT:-4}" \
  --set "topology.nodePools.default.gpuProduct=${GPU_PRODUCT:-NVIDIA-A100-80GB}" \
  ${EXTRA_POOL_ARGS} \
  --set statusUpdater.nodeResourceTopology.enabled=true \
  --wait --timeout 5m

echo "[bootstrap] Installation de KAI Scheduler (gpuSharingMode=${GPU_SHARING_MODE:-NonMemoryEnforced})..."
if [ -n "${KAI_VERSION:-}" ]; then
  helm upgrade --install kai-scheduler \
    oci://ghcr.io/kai-scheduler/kai-scheduler/kai-scheduler \
    --namespace kai-scheduler \
    --create-namespace \
    --version "${KAI_VERSION}" \
    -f /manifests/20-runai/kai-scheduler-values.yaml \
    --set "global.gpuSharingMode=${GPU_SHARING_MODE:-NonMemoryEnforced}" \
    --wait --timeout 5m
else
  helm upgrade --install kai-scheduler \
    oci://ghcr.io/kai-scheduler/kai-scheduler/kai-scheduler \
    --namespace kai-scheduler \
    --create-namespace \
    -f /manifests/20-runai/kai-scheduler-values.yaml \
    --set "global.gpuSharingMode=${GPU_SHARING_MODE:-NonMemoryEnforced}" \
    --wait --timeout 5m
fi

echo "[bootstrap] Application des namespaces et des projets/queues..."
kubectl apply -f /manifests/00-cluster/namespaces.yaml

echo "[bootstrap] Attente que le webhook queue-controller de KAI Scheduler soit prêt..."
TRIES=0
until kubectl get endpoints -n kai-scheduler queue-controller -o jsonpath='{.subsets[0].addresses[0].ip}' 2>/dev/null | grep -qE '[0-9]'; do
  TRIES=$((TRIES + 1))
  if [ "$TRIES" -ge 40 ]; then
    echo "[bootstrap] Timeout en attendant l'endpoint queue-controller." >&2
    kubectl get pods -n kai-scheduler
    exit 1
  fi
  sleep 3
done

RETRIES=0
until kubectl apply -f /manifests/30-projects/; do
  RETRIES=$((RETRIES + 1))
  if [ "$RETRIES" -ge 15 ]; then
    echo "[bootstrap] Échec d'application de /manifests/30-projects/ après ${RETRIES} tentatives." >&2
    kubectl get pods -n kai-scheduler
    exit 1
  fi
  echo "[bootstrap] Webhook KAI en cours d'initialisation, nouvelle tentative dans 5s (${RETRIES}/15)..."
  sleep 5
done

echo "[bootstrap] Cluster prêt !"
kubectl get nodes -o custom-columns='NAME:.metadata.name,PRODUCT:.metadata.labels.nvidia\.com/gpu\.product,GPUS:.status.allocatable.nvidia\.com/gpu'
kubectl get queues.scheduling.run.ai -A
