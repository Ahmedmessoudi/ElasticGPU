# ElasticGPU — Mutualisation et allocation dynamique de GPU avec KAI Scheduler

Solution reproductible de **mutualisation et d'allocation dynamique de ressources GPU** sur Kubernetes avec **NVIDIA KAI Scheduler** (ordonnanceur open source issu de Run:ai), conçue pour un **mini-projet académique** :

- **Portable & flexible** : fonctionne aussi bien en local via **Docker Compose** (cluster `k3s` + `fake-gpu-operator`, Prometheus, Grafana) que sur un cluster Kubernetes réel (data center de la faculté, on-premise ou cloud) avec le **NVIDIA GPU Operator**.
- **Reproductible** : tous les manifests, scripts, workloads, scénarios (S0–S5) et scripts de benchmark sont versionnés.

---

## Structure du dépôt

```text
.
├── prompt.md                        # Cahier des charges et prompt de référence
├── README.md                        # Guide de démarrage rapide
├── docker-compose.yml               # Stack locale (k3s + KAI + Prometheus + Grafana)
├── docs/
│   ├── 00-cadrage.md                # Cadrage, choix techniques, planning mini-projet
│   ├── 02-installation.md           # Guide d'installation (Docker Compose & cluster réel)
│   ├── 05-resultats.md              # Protocole de mesure et modèle d'analyse
│   ├── demo-test-guide.md           # Guide de test et de démonstration pas à pas (S0–S5 + Grafana)
│   └── rapport.md                   # Rapport détaillé du mini-projet
├── manifests/
│   ├── 00-cluster/                  # Namespaces et test GPU de base
│   ├── 10-monitoring/               # Prometheus, ServiceMonitor DCGM, Grafana dashboard
│   ├── 20-runai/                    # Values Helm pour KAI Scheduler
│   ├── 30-projects/                 # Queues (départements/équipes) et PriorityClasses
│   └── 40-scenarios/                # Manifests des scénarios S0 à S5
├── workloads/
│   ├── training/                    # Job d'entraînement PyTorch (CPU/CUDA auto)
│   ├── inference/                   # Service FastAPI d'inférence + métriques Prometheus
│   └── notebook/                    # Pod Jupyter interactif
├── scripts/
│   ├── configure_cluster.py         # Générateur de queues et scénarios selon le nombre de GPU
│   ├── install-gpu-operator.sh      # Installation GPU Operator (cluster réel) ou Fake GPU Operator
│   ├── install-runai.sh             # Installation KAI Scheduler via Helm
│   ├── compose-bootstrap.sh         # Script exécuté dans Docker Compose pour initialiser k3s
│   └── benchmark/
│       ├── run_scenarios.py         # Exécution automatisée des scénarios S0–S5 (répétitions + collecte CSV)
│       ├── analyze_results.py       # Agrégation statistiques, coûts et graphiques PNG
│       └── requirements.txt         # Dépendances Python (kubernetes, pandas, matplotlib, requests)
├── .env.example                     # Variables d'environnement portables par fournisseur
└── results/
    └── README.md                    # Format des CSV/JSON produits par le benchmark
```

---

## Démarrage rapide (Docker Compose)

1. Lancer le cluster local `k3s` + `Prometheus` + `Grafana` et provisionner automatiquement `fake-gpu-operator`, `kai-scheduler` et les queues :
   ```bash
   docker-compose up -d
   ```
2. Vérifier l'état du bootstrap et des nœuds :
   ```bash
   docker-compose logs -f bootstrap
   kubectl --kubeconfig .kube/kubeconfig.yaml get nodes
   kubectl --kubeconfig .kube/kubeconfig.yaml get queues.scheduling.run.ai -A
   ```
3. Accéder à Grafana : `http://localhost:3000` (identifiants par défaut : `admin` / `elasticgpu`) et à Prometheus : `http://localhost:9090`.
4. Exécuter les scénarios de benchmark (S0 à S5) :
   ```bash
   pip install -r scripts/benchmark/requirements.txt
   python scripts/benchmark/run_scenarios.py --kubeconfig .kube/kubeconfig.yaml --repeats 3
   python scripts/benchmark/analyze_results.py
   ```

Pour un déploiement sur le **data center de la faculté** (cluster Kubernetes réel avec GPU NVIDIA) ou pour adapter les quotas à `N` GPU (`python scripts/configure_cluster.py --gpus N`), voir [docs/02-installation.md](docs/02-installation.md).
