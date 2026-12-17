# Rapport de mini-projet : Mutualisation et allocation dynamique de GPU sur Kubernetes avec NVIDIA KAI Scheduler

## 1. Contexte, objectifs et fonctionnalités clés

### 1.1 Contexte et problématique

Ce projet s'inscrit dans un **cadre universitaire et académique** où plusieurs équipes de recherche et de formation (`team-datascience`, `team-vision`, `team-inference`) doivent partager un nombre limité de GPU sur une infrastructure susceptible d'évoluer (poste local pendant le développement, puis **data center de la faculté** ou cluster cloud).

Dans une configuration Kubernetes standard (`default-scheduler`), l'attribution de GPU repose sur une réservation statique d'unités entières (`nvidia.com/gpu: 1`) souvent bornée par des `ResourceQuota` par namespace. Cette approche engendre trois formes de gaspillage :

1. **Capacité bloquée (*stranded capacity*)** : les GPU réservés par une équipe momentanément inactive restent inutilisables par une autre équipe ayant des jobs en file d'attente.
2. **Sous-utilisation interne** : les workloads légers (services d'inférence, notebooks Jupyter interactifs) bloquent un GPU entier alors qu'ils n'utilisent qu'une fraction de sa mémoire VRAM et de ses cœurs CUDA.
3. **Risque d'interblocage (*deadlock*)** : sans ordonnancement atomique (*gang scheduling*), deux jobs distribués peuvent chacun obtenir une partie de leurs workers et attendre indéfiniment les GPU restants.

### 1.2 Objectifs du projet

1. **Améliorer le taux d'utilisation des GPU** en remplaçant l'allocation statique par une mutualisation dynamique avec emprunt de capacité libre (*over-quota*).
2. **Réduire le temps d'attente en file** (*queue time*) tout en garantissant à chaque équipe son quota réservé par préemption.
3. **Densifier les charges légères** (inférence et notebooks) grâce au fractionnement GPU (`gpu-fraction`).
4. **Garantir une architecture portable et reproductible** : testable localement via **Docker Compose (`k3s` + `fake-gpu-operator`)** et déployable sur n'importe quel cluster Kubernetes réel (GPU homogènes ou hétérogènes).
5. **Évaluer l'efficacité sans dépendance monétaire** : mesurer le débit utile, les **GPU-heures (`GPU·h`)** consommées et l'**énergie estimée (`kWh`)** entre l'allocation statique (S0) et l'allocation dynamique (S1–S5).

### 1.3 Principales fonctionnalités de la solution

- **Quotas hiérarchiques & Sur-quota équitable (*fair-share*)** : file parente `department-ai` et sous-queues par équipe (`scheduling.run.ai/v2`) avec poids `overQuotaWeight` et plafond `limit: -1`.
- **Préemption basée sur la priorité** : séparation explicite entre jobs préemptibles (`elasticgpu-preemptible: 50`) et charges garanties non préemptibles (`elasticgpu-guaranteed: 125`).
- **Fractionnement GPU** : co-localisation de plusieurs services d'inférence ou notebooks sur un même GPU (`gpu-fraction: "0.25"` / `"0.5"`).
- **Gang scheduling atomique** : création automatique de `PodGroup` via `pod-grouper` pour les jobs distribués multi-workers.
- **Support multi-fournisseur et multi-GPU hétérogènes** : générateur [scripts/configure_cluster.py](../scripts/configure_cluster.py) adaptatif à `N` GPU et profil Compose `heterogeneous` (`NVIDIA-A100-80GB` + `Tesla-T4` via `nvidia.com/gpu.product`).
- **Observabilité temps réel** : exportateur K8s/KAI dédié (`metrics-exporter`), Prometheus et dashboard Grafana classant les pods par catégorie (`training`, `inference`, `notebook`, `system-k3s`, `gpu-operator`, `kai-scheduler`).
- **Suite de benchmark automatisée** : exécution répétée de S0–S5, export CSV/JSON et génération de graphiques comparatifs.

---

## 2. Architecture proposée et fonctionnement interne

### 2.1 Vue d'ensemble de l'architecture

```text
+-------------------------------------------------------------------------+
|                  Cluster Kubernetes (k3s local / Data Center)           |
|                                                                         |
|  +----------------------------------+   +----------------------------+  |
|  | KAI Scheduler (kai-scheduler)    |   | Nœuds GPU                  |  |
|  |  - kai-scheduler (ordonnanceur)  |-->|  - Fake GPU Operator (loc.)|  |
|  |  - binder (liaison & fractions)  |   |  - NVIDIA GPU Operator (DC)|  |
|  |  - pod-grouper (PodGroup / gang) |   |  - DCGM Exporter (GPU réel)|  |
|  |  - queue-controller (webhooks)   |   +----------------------------+  |
|  +----------------+-----------------+                                   |
|                   |                                                     |
|  +----------------v--------------------------------------------------+  |
|  | Hiérarchie des Queues (scheduling.run.ai/v2)                      |  |
|  |  department-ai (parent, quota total = 4 GPU)                      |  |
|  |   |- team-datascience (quota: 2, overQuotaWeight: 2, limit: -1)   |  |
|  |   |- team-vision      (quota: 1, overQuotaWeight: 1, limit: -1)   |  |
|  |   '- team-inference   (quota: 1, overQuotaWeight: 1, fractions)   |  |
|  +-------------------------------------------------------------------+  |
|                                                                         |
|  +-------------------------------------------------------------------+  |
|  | Observabilité (Docker Compose / Cluster)                          |  |
|  |  metrics-exporter (:9108) + inference (:8000)                     |  |
|  |           └──▶ Prometheus (:9090) ──▶ Grafana (:3000)             |  |
|  +-------------------------------------------------------------------+  |
+-------------------------------------------------------------------------+
```

### 2.2 Cycle de vie d'un Pod ordonnancé par KAI Scheduler

Lorsqu'un workload (Pod, Job ou Deployment) est soumis avec `schedulerName: kai-scheduler` et le label `kai.scheduler/queue: <équipe>` :

1. **Validation & Admission (`queue-controller` / webhooks)** : vérifie la cohérence de la queue cible et des annotations éventuelles de fractionnement (`gpu-fraction: "0.25"`).
2. **Groupement atomique (`pod-grouper`)** : crée automatiquement un objet `PodGroup` (`scheduling.run.ai/v2alpha2`) associé au contrôleur parent (ex. un `Job` avec `parallelism: 2` génère un `PodGroup` avec `minMember: 2`).
3. **Évaluation des quotas et du sur-quota (`kai-scheduler`)** :
   - Tant que la consommation de la queue reste $\le$ `quota`, les pods sont ordonnancés dans leur **quota garanti**.
   - Au-delà du `quota` (si `limit: -1`), les pods éligibles (`PriorityClass < 100`, ici `elasticgpu-preemptible: 50`) peuvent emprunter les GPU libres des autres équipes selon les poids `overQuotaWeight` (*fair-share*).
   - Les pods non préemptibles (`PriorityClass >= 100`, ici `elasticgpu-guaranteed: 125`) sont réservés aux quotas garantis et déclenchent la **préemption** des jobs en sur-quota si la capacité est saturée.
4. **Placement & Liaison (`binder`)** : attribue le pod au nœud GPU retenu (et gère l'allocation logique des fractions GPU sur le même périphérique).

---

## 3. Approche de simulation et portabilité multi-fournisseur

### 3.1 Pourquoi simuler via Docker Compose + `k3s` + `fake-gpu-operator` ?

Dans un contexte académique (durée courte, absence d'accès permanent à un cluster multi-GPU physique dès le premier jour), nous avons adopté une **architecture à deux modes strictement compatibles** :

- **Mode local (Docker Compose)** : un cluster Kubernetes réel (`rancher/k3s`) s'exécute dans des conteneurs Docker privilégiés (`k3s-server` + `k3s-gpu-worker`). L'opérateur **`fake-gpu-operator`** expose des ressources `nvidia.com/gpu` (par défaut 4 × `NVIDIA-A100-80GB`) et les métriques de topologie NRT (*NodeResourceTopology*) sans nécessiter de matériel datacenter.
- **Mode cible (Data center de la faculté / Cloud)** : les mêmes manifests Kubernetes (`Queue`, `PriorityClass`, `Job`, `Deployment`, `Pod`) se déploient sans modification sur un cluster réel équipé du **NVIDIA GPU Operator** et du **DCGM Exporter**.

### 3.2 Ce que la simulation valide réellement vs ses limites

| Aspect | Validé en simulation (`fake-gpu-operator`) | Nécessite un vrai GPU (Data center) |
|---|---|---|
| Logique Kubernetes (`Queue`, `PodGroup`, `PriorityClass`) | 100 % identique (vrai API server `k3s` + vrai KAI Scheduler) | Identique |
| Emprunt over-quota, préemption et gang scheduling | Mesurés réellement (événements, temps d'attente) | Identique |
| Fractionnement (`gpu-fraction: "0.25"`) | Ordonnancement & comptage de capacité exacts | Isolation VRAM réelle (`HamiCore` / MIG) et contention CUDA |
| Métriques matérielles DCGM (`DCGM_FI_DEV_GPU_UTIL`, VRAM) | Non émises (absence de silicium NVIDIA dans `k3s` virtuel) | Mesurées par DCGM Exporter |

### 3.3 Support multi-fournisseur et clusters hétérogènes (plusieurs modèles de GPU)

- **Générateur paramétrable** : [scripts/configure_cluster.py](../scripts/configure_cluster.py) adapte automatiquement les quotas (`team-datascience`, `team-vision`, `team-inference`) et les scénarios S0–S5 à n'importe quel nombre de GPU (`--gpus N`) et à une image CUDA poussée sur un registry (`--image ... --cuda-workload`).
- **Configuration centralisée** : [.env.example](../.env.example) regroupe les variables portables (`MODE=fake|real`, `DRIVER_ENABLED`, `GPU_SHARING_MODE`, `GPU_TDP_WATTS`). Aucune unité monétaire (`USD`) n'est imposée : l'efficacité est évaluée en **GPU-heures (`GPU·h`)** et en **énergie estimée (`kWh`)**.
- **Hétérogénéité GPU** : un profil Compose `heterogeneous` ajoute un second nœud (`k3s-gpu-worker-secondary` avec `Tesla-T4` en plus des `NVIDIA-A100-80GB`), et [workloads/heterogeneous-example.yaml](../workloads/heterogeneous-example.yaml) illustre le ciblage par `nodeSelector` et `nodeAffinity` sur le label standard `nvidia.com/gpu.product`.

---

## 4. Choix technologiques et kit logiciel utilisé

### 4.1 Inventaire technique

| Couche | Technologie / Outil | Version / Référence | Rôle dans le projet |
|---|---|---|---|
| **Orchestration conteneur** | Docker Compose | `v5.2.0` (`docker-compose.yml`) | Environnement local reproductible en une commande |
| **Cluster Kubernetes** | `rancher/k3s` | `v1.31.4-k3s1` | Control plane (`k3s-server`) et nœud(s) worker(s) |
| **Provisionnement** | `alpine/k8s` (`kubectl` + `helm`) | `1.31.4` | Exécution automatique de `compose-bootstrap.sh` |
| **Virtualisation GPU (local)** | `fake-gpu-operator` (Run:ai) | `0.2.1` (`ghcr.io/run-ai/fake-gpu-operator`) | Simulation de 4 GPU A100 (+ T4 optionnels) sur `k3s` |
| **Opérateur GPU (réel)** | NVIDIA GPU Operator | Chart Helm `nvidia/gpu-operator` | Drivers, container toolkit, device plugin, DCGM (data center) |
| **Ordonnanceur GPU** | **NVIDIA KAI Scheduler** | `0.19.2` (`ghcr.io/kai-scheduler/kai-scheduler`) | Queues hiérarchiques, sur-quota, préemption, `gpu-fraction`, gang scheduling |
| **Collecte & stockage métriques** | Prometheus | `prom/prometheus:v2.55.1` | Scraping toutes les 5 s (`metrics-exporter`, `inference-local`, `dcgm`) |
| **Exportateur K8s/KAI** | Python (`kubernetes` + `prometheus-client`) | `scripts/exporter/exporter.py` | Expose état k3s, GPU alloués, quotas et pods par catégorie (`:9108`) |
| **Visualisation** | Grafana | `grafana/grafana:11.3.0` | Dashboard auto-provisionné `ElasticGPU` (`:3000`) |
| **Workloads IA** | Python `3.11`, FastAPI, Uvicorn, NumPy / PyTorch CUDA | `workloads/training`, `inference`, `notebook` | Entraînement, service d'inférence `/predict` + `/metrics`, Jupyter |
| **Benchmark & Analyse** | Python (`kubernetes`, `pandas`, `matplotlib`) | `scripts/benchmark/` | Exécution automatisée S0–S5, export CSV/JSON et graphiques PNG |

### 4.2 Justification des choix technologiques

- **NVIDIA KAI Scheduler vs Run:ai commercial** : KAI Scheduler est open source, ne nécessite aucune licence ni control plane SaaS, et conserve exactement les mêmes API (`scheduling.run.ai/v2`, `Queue`, `PodGroup`, `gpu-fraction`) pour rester transférable vers un cluster Run:ai complet.
- **`rancher/k3s` + `fake-gpu-operator` dans Docker Compose** : permet de tester un véritable API server Kubernetes et de simuler 4 à 6 GPU (homogènes ou hétérogènes) sur un simple PC portable, sans coût cloud ni blocage matériel en attendant l'accès au data center de la faculté.
- **Exportateur Python dédié (`metrics-exporter`) + Prometheus + Grafana** : `fake-gpu-operator` n'expose pas de métriques DCGM matérielles ; un exportateur léger interrogeant directement l'API Kubernetes et les CRDs `Queue` offre une observabilité complète dès le démarrage local.
- **Workloads bi-mode (Python/NumPy léger + variante `Dockerfile.gpu` PyTorch CUDA)** : évite de télécharger des images de plusieurs Go lors des tests d'ordonnancement locaux tout en permettant des mesures GPU réelles sur le data center.

---

## 5. Fonctionnement de la visualisation Grafana et de l'observabilité

### 5.1 Pipeline de données temps réel

1. **`metrics-exporter` (`:9108/metrics`)** interroge l'API Kubernetes de `k3s-server` toutes les 5 secondes via le kubeconfig partagé (`.kube/kubeconfig.yaml`) et calcule les métriques agrégées en temps réel.
2. **`inference-local` (`:8000/metrics`, profil `workloads`)** expose les compteurs et histogrammes Prometheus du microservice FastAPI (`elasticgpu_inference_requests_total`, `elasticgpu_inference_latency_seconds`).
3. **`dcgm-exporter-host` (`:9400/metrics`, optionnel sur GPU physiques)** fournit `DCGM_FI_DEV_GPU_UTIL` et `DCGM_FI_DEV_FB_USED` (ou `ServiceMonitor` sur cluster réel via `kube-prometheus-stack`).
4. **Prometheus (`:9090`)** collecte ces cibles toutes les 5 secondes selon [manifests/10-monitoring/prometheus.yml](../manifests/10-monitoring/prometheus.yml).
5. **Grafana (`:3000`)** provisionne automatiquement la source de données (`uid: Prometheus`) et le dashboard [manifests/10-monitoring/grafana-dashboard-gpu.json](../manifests/10-monitoring/grafana-dashboard-gpu.json), rafraîchi toutes les 5 secondes.

### 5.2 Organisation des panneaux et séparation des pods par catégorie

Le dashboard est structuré en 5 rangées complémentaires :

1. **Santé du cluster K3s & GPU disponibles** :
   - *Statut API K3s* (`elasticgpu_k3s_api_up` : `UP` / `DOWN`) ;
   - *État des nœuds K3s* (`elasticgpu_k3s_node_ready` distinguant `control-plane` et `worker`) ;
   - *GPU disponibles par nœud et modèle* (`elasticgpu_cluster_gpus_allocatable > 0`).
2. **Mutualisation & Quotas KAI** :
   - *Allocation GPU du cluster (%)* (`elasticgpu_cluster_gpu_allocation_pct`) ;
   - *GPU alloués vs Quota garanti par équipe* (`elasticgpu_queue_gpu_allocated` comparé à `elasticgpu_queue_gpu_quota`) — permet de visualiser immédiatement les emprunts en sur-quota et les retours au quota après préemption.
3. **Pods séparés par catégorie fonctionnelle (`elasticgpu_pod_category_count`)** :
   - *Pods Workloads* : classés en **`training`**, **`inference`**, **`notebook`** et `workload-other` selon leurs labels (`elasticgpu/workload`), annotations (`gpu-fraction`) et noms ;
   - *Pods Infrastructure* : classés en **`system-k3s`** (`kube-system`), **`gpu-operator`** et **`kai-scheduler`**.
4. **Suivi par équipe & Tableau temps réel** :
   - *Pods par équipe et état* (`Running`, `Pending`, `Succeeded`) ;
   - *Tableau détaillé* (`elasticgpu_workload_pod_gpu`) listant chaque pod actif, son équipe, sa catégorie, sa queue, son état et sa fraction/nombre de GPU.
5. **Métriques matérielles & applicatives (selon profil actif)** :
   - *Utilisation GPU matérielle (DCGM Exporter)* (actif sur GPU physiques en data center) ;
   - *Débit d'inférence (req/s)* (actif lorsque `inference-local` reçoit des requêtes `/predict`).

---

## 6. Scénarios d'expérimentation (S0 à S5)

| Scénario | Manifest(s) | Mécanisme testé | Comportement attendu |
|---|---|---|---|
| **S0 — Base statique** | `s0-static.yaml` | `ResourceQuota=1` par équipe, `default-scheduler` | `team-vision` et `team-inference` immobilisent 2 GPU inactifs ; `s0-ds-job-2` est rejeté par `ResourceQuota` malgré les GPU libres |
| **S1 — Sur-quota dynamique** | `s1-overquota.yaml` | Emprunt `overQuota` (`limit: -1`) via KAI | `team-datascience` (quota 2) lance 4 jobs simultanés en empruntant les 2 GPU libres des autres équipes (`Allocation GPU = 100 %`) |
| **S2 — Préemption** | `s2-preemption-phase1.yaml` + `phase2.yaml` | Réclamation de quota (`PriorityClass` `125` vs `50`) | 4 fillers (`50`) occupent le cluster ; l'arrivée de `s2-vision-reclaim` (`125`) préempte un filler en sur-quota pour garantir le SLA de `team-vision` |
| **S3 — GPU fractionnaire** | `s3-fractional.yaml` | Annotation `gpu-fraction: "0.25"` | 4 réplicas d'inférence de `team-inference` tournent simultanément sur un seul GPU (`4 × 0.25 = 1.0` unité) |
| **S4 — Charge mixte** | `s4-mixed.yaml` | Cohabitation multi-équipes & multi-catégories | Entraînements `team-datascience` (2 GPU) + `team-vision` (1 GPU) + inférence (`0.5` GPU) + notebook (`0.5` GPU) simultanés |
| **S5 — Gang scheduling** | `s5-gang.yaml` | `PodGroup` (`minMember: 2`) | `s5-blocker` prend 3 GPU (1 seul libre) ; les 2 workers de `s5-distributed` attendent ensemble sans blocage partiel jusqu'à libération |

---

## 7. Analyse des gains, limites et recommandations

### Gains démontrés par l'architecture
1. **Élimination de la capacité bloquée (S1 vs S0)** : les ressources inactives sont réallouées dynamiquement aux équipes ayant des travaux en file.
2. **Garantie de priorité (S2)** : la séparation `< 100` (préemptible) / `>= 100` (non préemptible) protège les équipes propriétaires contre la famine.
3. **Densification des charges légères (S3 & S4)** : le fractionnement GPU multiplie par 2 à 4 le nombre de services d'inférence ou notebooks hébergés par GPU physique.
4. **Fiabilité du calcul distribué (S5)** : le `PodGroup` évite les réservations partielles inutiles lors des pics de charge.

### Limites identifiées
- **Isolation mémoire logicielle (`NonMemoryEnforced`)** : sans `HamiCore` ni **MIG**, un pod fractionnaire peut dépasser sa VRAM allouée sur un vrai GPU et provoquer un OOM chez ses voisins.
- **Perte de progression à la préemption** : un job préemptible interrompu sans *checkpointing* doit reprendre son calcul depuis le dernier point de sauvegarde.
- **Exploitation** : introduction de CRDs (`Queue`, `PodGroup`), webhooks d'admission et sensibilité aux versions entre Kubernetes, GPU Operator et KAI Scheduler.

### Recommandations
1. **Politique de quotas** : garantir 70–80 % de la capacité en quotas stricts et laisser les jobs batch longs exploiter le surplus en `elasticgpu-preemptible`.
2. **Choix du mode de partage** : GPU entier pour les gros entraînements, **MIG** (A100/H100) pour l'inférence critique multi-tenant, **fractionnement KAI (`HamiCore`)** pour les notebooks et petits modèles sur GPU sans MIG (T4/L4/RTX).
3. **Checkpointing obligatoire** : sauvegarder périodiquement les poids sur volume persistant (PVC) pour les jobs préemptibles.

---

## 8. Comparaison avec les alternatives

| Solution | Quotas hiérarchiques & Over-quota | Fractionnement GPU | Gang scheduling | Cible principale |
|---|---|---|---|---|
| **Kubernetes `default-scheduler`** | Non (statique via `ResourceQuota`) | Non (sauf time-slicing global) | Non | Clusters généralistes simples |
| **KAI Scheduler (Run:ai OSS)** | Oui (`Queue`, `overQuotaWeight`, préemption) | Oui (`gpu-fraction`, `HamiCore`, MIG) | Oui (`PodGroup`) | IA/ML multi-équipes sur Kubernetes |
| **Volcano** | Oui (Queues) | Via plugins externes | Oui (`PodGroup`) | Batch HPC / IA générique sur K8s |
| **Slurm** | Oui (Fair-share, QOS) | Limitée (GRES/MIG) | Oui (natif) | Clusters HPC dédiés hors Kubernetes |

---

## 9. Résultats expérimentaux

> Les mesures brutes générées par `scripts/benchmark/run_scenarios.py` et les graphiques `results/fig_*.png` produits par `scripts/benchmark/analyze_results.py` sont documentés dans [docs/05-resultats.md](05-resultats.md). Ne reporter ici que les chiffres effectivement mesurés dans `results/summary.csv`.

---

## 10. Guide de démonstration et de test complet

Un guide pas à pas détaillant les commandes, vérifications et résultats attendus pour **chaque scénario (Test 0 à Test 9)** est disponible dans [docs/demo-test-guide.md](demo-test-guide.md).
