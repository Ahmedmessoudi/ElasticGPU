# Étape 0 : Cadrage du mini-projet

## 1. Contexte et objectif

Les GPU sont des ressources coûteuses et souvent sous-utilisées lorsqu'ils sont alloués statiquement par équipe (1 pod = 1 GPU entier réservé). L'objectif de ce mini-projet est de démontrer expérimentalement les gains apportés par une **mutualisation dynamique** via **NVIDIA KAI Scheduler** (ordonnanceur open source de Run:ai) sur Kubernetes :

- augmentation du taux d'utilisation GPU ;
- réduction du temps d'attente en file (*queue time*) ;
- partage équitable (*fair-share*) et emprunt de capacité libre (*over-quota*) avec préemption ;
- densification des charges légères (inférence / notebooks) par fractionnement GPU (`gpu-fraction`) ;
- estimation de la réduction de coût par heure de GPU utile.

---

## 2. Environnement et flexibilité d'infrastructure

L'infrastructure cible finale reste flexible (data center de la faculté, serveur on-premise ou cloud). Pour permettre un développement et une démonstration rapides sans dépendre immédiatement du data center, la solution adopte une **architecture à deux modes strictement compatibles** :

| Élément | Mode local (Docker Compose) | Mode cible (Data center faculté / Cloud) |
|---|---|---|
| Infrastructure | Docker Compose (`rancher/k3s` server + agent) | Cluster Kubernetes (k3s, kubeadm, EKS, AKS, GKE) |
| Nombre de nœuds GPU | 1 worker `k3s` simulé (`4` GPU virtuels A100) | `N` nœuds GPU physiques (`[À COMPLÉTER selon le DC]`) |
| Modèle de GPU | Simulé via `fake-gpu-operator` (poste local : RTX 4050 6 GiB) | GPU NVIDIA du data center (`[T4 / L4 / A100 / RTX]`) |
| Kubernetes | `v1.31.4-k3s1` | `1.29+` |
| Ordonnanceur | **KAI Scheduler** (open source, Helm OCI) | **KAI Scheduler** (ou Run:ai complet si licence disponible) |
| Opérateur GPU | `fake-gpu-operator` (`ghcr.io/run-ai/fake-gpu-operator`) | NVIDIA `gpu-operator` (`helm.ngc.nvidia.com/nvidia`) |
| Monitoring | Prometheus + Grafana (Docker Compose) | `kube-prometheus-stack` + DCGM Exporter |

### Pourquoi choisir KAI Scheduler ?

1. **Open source et sans licence** : contrairement à la suite complète NVIDIA Run:ai (qui nécessite un control plane SaaS/on-prem et une licence), **KAI Scheduler** fournit le moteur d'ordonnancement complet (queues `scheduling.run.ai/v2`, quotas garantis, over-quota, préemption, `PriorityClass`, `gpu-fraction`, `PodGroup` / gang scheduling).
2. **Mêmes API que Run:ai** : les manifests de queues et de workloads écrits pour KAI Scheduler sont directement compatibles avec l'écosystème Run:ai.
3. **Adapté au format mini-projet** : déploiement en quelques minutes via Helm, reproductible sur laptop via Docker Compose comme sur un cluster de faculté.

---

## 3. Hypothèses et risques identifiés

| Risque | Impact | Mitigation retenue |
|---|---|---|
| Accès tardif ou limité au data center de la faculté | Impossibilité de tester sur plusieurs GPU physiques | Cluster `k3s` + `fake-gpu-operator` dans Docker Compose exposant 4 GPU virtuels pour valider 100 % des mécanismes d'ordonnancement |
| GPU physique unique ou absent pour les tests de latence réelle | Pas de mesure matérielle DCGM/CUDA en mode simulé | Séparation claire dans `results/` entre métriques d'ordonnancement (réelles sur `k3s`) et métriques matérielles CUDA/DCGM (mesurées uniquement quand un vrai GPU est présent) |
| Fractionnement logiciel sans isolation mémoire stricte | Risque d'OOM si deux pods dépassent la VRAM physique | Documentation du choix `NonMemoryEnforced` vs `HamiCore` / `MIG` et recommandation explicite dans le rapport |
| Durée courte du mini-projet | Dérive sur l'installation manuelle | Automatisation complète par scripts, manifests versionnés et benchmark Python |

---

## 4. Planning réaliste (mini-projet sur 3 semaines)

| Semaine | Étapes du cahier des charges | Livrables principaux |
|---|---|---|
| **Semaine 1** | Étapes 0, 1 et 2 : Cadrage, stack Docker Compose (`k3s` + `fake-gpu-operator`), monitoring Prometheus/Grafana | `docs/00-cadrage.md`, `docker-compose.yml`, `manifests/00-cluster/`, `manifests/10-monitoring/` |
| **Semaine 2** | Étapes 3, 4 et 5 : KAI Scheduler, queues/priorités (`team-datascience`, `team-vision`, `team-inference`), workloads | `manifests/20-runai/`, `manifests/30-projects/`, `workloads/` |
| **Semaine 3** | Étapes 6, 7 et 8 : Exécution des scénarios S0–S5 (sur Docker Compose et/ou cluster faculté), graphiques, rapport final et démo | `manifests/40-scenarios/`, `scripts/benchmark/`, `results/*.csv`, `docs/05-resultats.md`, `docs/rapport.md` |
