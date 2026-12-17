# Guide d'installation (Docker Compose & Cluster réel)

Ce guide couvre les deux modes d'exécution :
1. **Mode A — Local via Docker Compose** (recommandé pour développer et tester rapidement sans GPU multi-nœuds).
2. **Mode B — Cluster Kubernetes réel** (data center de la faculté, serveur on-premise ou cloud).

---

## Mode A : Démarrage local avec Docker Compose

### Prérequis
- Docker Desktop / Docker Engine avec `docker-compose` (v2+ / v5+)
- ~6 Go de RAM disponibles pour Docker (pour `k3s-server`, `k3s-agent`, `kai-scheduler`, `prometheus`, `grafana`)

### Lancement
```bash
# Cluster local homogène (4x NVIDIA-A100-80GB simulés) :
docker-compose up -d

# Option hétérogène (2 nœuds simulés : 4x NVIDIA-A100-80GB + 2x Tesla-T4) :
docker-compose --profile heterogeneous up -d
```

Le service `bootstrap` exécute automatiquement [scripts/compose-bootstrap.sh](../scripts/compose-bootstrap.sh) :
1. Attend que le nœud `k3s-gpu-worker` (et `k3s-gpu-worker-secondary` si le profil `heterogeneous` est actif) soit `Ready`.
2. Applique les labels de pool (`run.ai/simulated-gpu-node-pool=default` et `secondary` le cas échéant).
3. Installe **Fake GPU Operator** (`oci://ghcr.io/run-ai/fake-gpu-operator/fake-gpu-operator`) avec les modèles de GPU configurés.
4. Installe **KAI Scheduler** (`oci://ghcr.io/kai-scheduler/kai-scheduler/kai-scheduler`, `--set global.gpuSharingMode=NonMemoryEnforced`).
5. Applique les namespaces (`manifests/00-cluster/`), les queues et priorités (`manifests/30-projects/`).

Pour tester le ciblage de plusieurs modèles de GPU sur le cluster hétérogène, voir [workloads/heterogeneous-example.yaml](../workloads/heterogeneous-example.yaml).

### Vérifications
```bash
docker-compose logs -f bootstrap
kubectl --kubeconfig .kube/kubeconfig.yaml get nodes -o wide
kubectl --kubeconfig .kube/kubeconfig.yaml get pods -n gpu-operator
kubectl --kubeconfig .kube/kubeconfig.yaml get pods -n kai-scheduler
kubectl --kubeconfig .kube/kubeconfig.yaml get queues.scheduling.run.ai -A
```

Interfaces locales :
- **Grafana** : `http://localhost:3000` (`admin` / `elasticgpu`)
- **Prometheus** : `http://localhost:9090`

---

## Mode B : Déploiement sur un cluster Kubernetes réel (Data center / Cloud)

### Prérequis
- Accès `kubectl` administrateur vers le cluster cible (`Kubernetes >= 1.29`)
- `helm` v3+ installé localement
- Nœuds GPU NVIDIA (sans driver pré-installé si géré par le GPU Operator, ou avec `--set driver.enabled=false` si les drivers hôtes sont déjà installés)

### Étape 1 : Namespaces & NVIDIA GPU Operator
```bash
kubectl apply -f manifests/00-cluster/namespaces.yaml
MODE=real bash scripts/install-gpu-operator.sh
```
Puis tester l'accès GPU réel :
```bash
kubectl apply -f manifests/00-cluster/gpu-test-pod.yaml
kubectl logs -n gpu-test gpu-test
```

### Étape 2 : Monitoring (`kube-prometheus-stack` + DCGM)
```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
  --namespace monitoring --create-namespace \
  -f manifests/10-monitoring/kube-prometheus-values.yaml
kubectl apply -f manifests/10-monitoring/dcgm-servicemonitor.yaml
```
Importer ensuite [manifests/10-monitoring/grafana-dashboard-gpu.json](../manifests/10-monitoring/grafana-dashboard-gpu.json) dans Grafana.

### Étape 3 : Installer KAI Scheduler
```bash
bash scripts/install-runai.sh
kubectl get pods -n kai-scheduler
```
> **Note version :** Le script utilise par défaut la chart OCI officielle `oci://ghcr.io/kai-scheduler/kai-scheduler/kai-scheduler` avec `global.gpuSharingMode=NonMemoryEnforced` (surchargeable via `KAI_VERSION` et `GPU_SHARING_MODE`). Si votre cluster autorise HAMi-core pour l'isolation mémoire stricte, passez `GPU_SHARING_MODE=HamiCore`.

### Étape 4 : Adapter au nombre de GPU du fournisseur et appliquer les queues
Copier `.env.example` vers `.env` pour centraliser vos variables (`MODE`, `DRIVER_ENABLED`, `GPU_SHARING_MODE`, `GPU_TDP_WATTS`, `PROMETHEUS_URL`, etc.), puis générer les queues et scénarios adaptés au nombre exact de GPU physiques du cluster (ex. `2`, `4` ou `8` GPU) :
```bash
# Exemple pour un cluster de 8 GPU avec image PyTorch CUDA du registry de la faculté :
python scripts/configure_cluster.py --gpus 8 --image registry.faculte.edu/ml/elasticgpu-training:gpu --cuda-workload

# Ou pour un test rapide avec l'image par défaut (sans GPU CUDA) sur 2 GPU :
python scripts/configure_cluster.py --gpus 2

kubectl apply -f manifests/30-projects/
kubectl get queues.scheduling.run.ai -A
```

### Cas des clusters hétérogènes (plusieurs modèles de GPU : ex. A100 + T4 + L4)
- **Découverte automatique :** NVIDIA GPU Operator (via GPU Feature Discovery) labellise chaque nœud avec `nvidia.com/gpu.product`.
- **Ciblage par workload :** les pods sélectionnent un modèle précis via `nodeSelector` (`nvidia.com/gpu.product`) ou plusieurs modèles compatibles via `nodeAffinity` (voir [workloads/heterogeneous-example.yaml](../workloads/heterogeneous-example.yaml)).
- **Partitionnement strict (optionnel) :** pour isoler les quotas entre modèles de GPU différents (ne pas mélanger 1 quota A100 et 1 quota T4), KAI Scheduler supporte le label `kai.scheduler/node-pool` et les CRDs `NodePool` (`kai.resources/v1alpha1`) / `SchedulingShard`.
