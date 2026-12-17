# Guide de test et de démonstration pas à pas (Soutenance)

Ce guide permet de tester **tous les scénarios possibles** devant un jury ou lors de votre validation finale, en observant chaque comportement à la fois en ligne de commande (`kubectl`) et en temps réel dans **Grafana** (`http://localhost:3000`).

---

## Prérequis & Vérification initiale (Test 0)

### 0.1 Démarrer toute la stack locale
```powershell
docker compose up -d --build
docker compose logs -f bootstrap
```
Attendez la ligne `[bootstrap] Cluster prêt !` et la sortie `exited with code 0`.

### 0.2 Vérifier les composants et le monitoring
```powershell
# Raccourci pratique dans PowerShell pour éviter de retaper --kubeconfig :
$env:KUBECONFIG = "$PWD\.kube\kubeconfig.yaml"

# Vérifier les nœuds, GPU simulés et queues KAI :
kubectl get nodes -o custom-columns='NAME:.metadata.name,PRODUCT:.metadata.labels.nvidia\.com/gpu\.product,GPUS:.status.allocatable.nvidia\.com/gpu'
kubectl get pods -A
kubectl get queues.scheduling.run.ai -A
```
- **Attendu :** `k3s-gpu-worker` affiche `NVIDIA-A100-80GB` et `4` GPU ; les pods `gpu-operator` et `kai-scheduler` sont `Running` ; les queues `department-ai`, `team-datascience`, `team-vision`, `team-inference` existent.
- **Grafana :** Ouvrir `http://localhost:3000` (`admin` / `elasticgpu`), dashboard **ElasticGPU — Mutualisation GPU & Inférence**.
  - *Statut API K3s* = `UP`
  - *État des nœuds K3s* = `Ready` (`k3s-server` + `k3s-gpu-worker`)
  - *GPU disponibles* = `4`
  - *Pods Infrastructure* = `system-k3s`, `gpu-operator`, `kai-scheduler` tous `Running`.

---

## Test 1 — Scénario S0 : Allocation statique (référence sans mutualisation)

**Objectif :** Montrer que sans KAI Scheduler, des `ResourceQuota` statiques bloquent une équipe même quand des GPU du cluster sont inutilisés.

```powershell
kubectl apply -f manifests/40-scenarios/s0-static.yaml
```

**Observations à montrer :**
1. Le 2ᵉ job (`s0-ds-job-2`) ou son pod est **bloqué par le `ResourceQuota`** de `team-datascience` (`quota=1`) :
   ```powershell
   kubectl get pods -A -l elasticgpu/scenario=s0
   kubectl describe job s0-ds-job-2 -n team-datascience
   ```
2. Pendant ce temps, `s0-vision-idle` et `s0-inference-idle` immobilisent 2 GPU sans calcul réel.
3. Dans Grafana, `Allocation GPU du cluster (%)` plafonne malgré la file d'attente.

**Nettoyage avant le test suivant (important : supprime le `ResourceQuota` statique) :**
```powershell
kubectl delete -f manifests/40-scenarios/s0-static.yaml --ignore-not-found
```

---

## Test 2 — Scénario S1 : Quotas garantis + Sur-quota dynamique

**Objectif :** Prouver que `team-datascience` (quota garanti = 2 GPU) peut emprunter automatiquement les 2 GPU libres des autres équipes pour exécuter 4 jobs en parallèle.

```powershell
kubectl apply -f manifests/40-scenarios/s1-overquota.yaml
kubectl get pods -n team-datascience -w
```

**Observations à montrer :**
1. Les **4 pods** `s1-ds-job-1..4` passent rapidement à `Running` simultanément (`schedulerName: kai-scheduler`).
2. Dans Grafana :
   - `Allocation GPU du cluster (%)` monte à **100 %** ;
   - `GPU alloués vs Quota garanti` affiche `team-datascience (alloué) = 4` au-dessus de la ligne `team-datascience (quota) = 2` ;
   - `Pods Workloads par catégorie` montre `training (Running) = 4`.

**Nettoyage :**
```powershell
kubectl delete -f manifests/40-scenarios/s1-overquota.yaml --ignore-not-found
```

---

## Test 3 — Scénario S2 : Réclamation de quota et Préemption

**Objectif :** Montrer qu'un job prioritaire (`elasticgpu-guaranteed`, valeur `125`) réclamant son quota garanti évince immédiatement un job en sur-quota (`elasticgpu-preemptible`, valeur `50`).

```powershell
# Phase 1 : team-datascience sature les 4 GPU avec 4 jobs préemptibles (durée 45s)
kubectl apply -f manifests/40-scenarios/s2-preemption-phase1.yaml
kubectl get pods -n team-datascience
```
Attendez ~8–10 secondes que les 4 pods `s2-filler` soient `Running` (100 % GPU dans Grafana), puis lancez la phase 2 :
```powershell
# Phase 2 : team-vision réclame son quota garanti de 1 GPU
kubectl apply -f manifests/40-scenarios/s2-preemption-phase2.yaml
```

**Observations à montrer :**
1. Vérifier la préemption sur les événements Kubernetes :
   ```powershell
   kubectl get pods -n team-datascience -n team-vision -l elasticgpu/scenario=s2
   kubectl get events -n team-datascience --sort-by=.lastTimestamp | Select-Object -Last 10
   ```
2. Un des 4 pods de `s2-filler` est préempté/terminé pour libérer 1 GPU, et `s2-vision-reclaim` passe `Running` dans `team-vision`.
3. Dans Grafana, la courbe `team-datascience (alloué)` redescend de `4` à `3` pendant que `team-vision (alloué)` passe à `1`.

**Nettoyage :**
```powershell
kubectl delete -f manifests/40-scenarios/s2-preemption-phase2.yaml --ignore-not-found
kubectl delete -f manifests/40-scenarios/s2-preemption-phase1.yaml --ignore-not-found
```

---

## Test 4 — Scénario S3 : Fractionnement GPU (`gpu-fraction: "0.25"`)

**Objectif :** Montrer la densification : exécuter 4 services d'inférence sur un **seul** GPU logique au lieu d'en bloquer 4.

```powershell
kubectl apply -f manifests/40-scenarios/s3-fractional.yaml
kubectl get pods -n team-inference -o wide
```

**Observations à montrer :**
1. Les **4 pods** `s3-inference-fractional-*` passent `Running` dans `team-inference` alors que le quota garanti de `team-inference` est de **1 GPU**.
2. Dans Grafana :
   - `GPU alloués` pour `team-inference` vaut **`1`** (`4 × 0.25`) ;
   - `Pods Workloads par catégorie` affiche `inference (Running) = 4` ;
   - Le tableau *Détail des Pods Workloads* affiche `0.25` dans la colonne `GPU` pour chaque pod.

**Nettoyage :**
```powershell
kubectl delete -f manifests/40-scenarios/s3-fractional.yaml --ignore-not-found
```

---

## Test 5 — Scénario S4 : Charge mixte simultanée (Training + Inférence + Notebook)

**Objectif :** Démontrer la cohabitation équitable entre les 3 équipes et les 3 catégories de workloads.

```powershell
kubectl apply -f manifests/40-scenarios/s4-mixed.yaml
kubectl get pods -A -l elasticgpu/scenario=s4
```

**Observations à montrer :**
1. Dans Grafana, `Pods Workloads par catégorie` sépare simultanément :
   - `training` (`s4-ds-train` × 2 + `s4-vision-train` × 1 = 3 pods) ;
   - `inference` (`s4-inference-frac-1` à `0.5` GPU) ;
   - `notebook` (`s4-notebook-frac-2` à `0.5` GPU).
2. Le tableau *Détail des Pods Workloads* affiche la répartition complète en temps réel.

**Nettoyage :**
```powershell
kubectl delete -f manifests/40-scenarios/s4-mixed.yaml --ignore-not-found
```

---

## Test 6 — Scénario S5 : Gang scheduling (Job distribué atomique)

**Objectif :** Vérifier qu'un job distribué à 2 workers ne démarre pas à moitié si un seul GPU est libre (absence d'interblocage).

```powershell
kubectl apply -f manifests/40-scenarios/s5-gang.yaml
```

**Observations à montrer immédiatement (dans les 15 premières secondes) :**
```powershell
kubectl get pods -A -l elasticgpu/scenario=s5
kubectl get podgroups.scheduling.run.ai -A
```
1. `s5-blocker` occupe **3 GPU** (il ne reste qu'**1 GPU libre**).
2. Les **2 pods** de `s5-distributed` restent ensemble en **`Pending`** (KAI `pod-grouper` a créé un `PodGroup` avec `minMember = 2`) — aucun des deux ne gaspille le 4ᵉ GPU seul.
3. Dès que `s5-blocker` se termine (après 15 s), les **2 workers** de `s5-distributed` passent **`Running` simultanément**.

**Nettoyage :**
```powershell
kubectl delete -f manifests/40-scenarios/s5-gang.yaml --ignore-not-found
```

---

## Test 7 — Métriques d'inférence en direct (`--profile workloads`)

**Objectif :** Alimenter le panneau Grafana *Débit d'inférence (req/s)* avec de vraies requêtes FastAPI.

```powershell
docker compose --profile workloads up -d --build inference-local
1..60 | ForEach-Object { Invoke-RestMethod -Method Post http://localhost:8000/predict | Out-Null; Start-Sleep -Milliseconds 150 }
```
- **Attendu :** Le panneau *Débit d'inférence (req/s)* affiche la courbe en direct dans Grafana.

---

## Test 8 — Benchmark complet automatisé et graphiques (`--profile benchmark`)

**Objectif :** Exécuter automatiquement **S0 à S5** (3 répétitions par scénario), enregistrer les mesures brutes dans `results/` et générer les graphiques pour le rapport.

```powershell
docker compose --profile benchmark run --rm benchmark-runner
```
- **Livrables générés dans `results/` :**
  - `results/raw_runs.csv` et `results/pod_events.csv`
  - `results/summary.csv` et `results/summary.json`
  - `results/fig_utilization.png`, `results/fig_queue_time.png`, `results/fig_efficiency_comparison.png`

---

## Test 9 (Optionnel) — Cluster hétérogène multi-GPU (`A100` + `Tesla-T4`)

**Objectif :** Montrer que la solution gère plusieurs modèles de GPU sur des nœuds distincts.

```powershell
docker compose --profile heterogeneous up -d --force-recreate bootstrap
docker compose logs -f bootstrap
kubectl apply -f workloads/heterogeneous-example.yaml
kubectl get pods -A -o wide
```
- **Attendu :** Dans Grafana (*GPU disponibles par nœud et modèle*), `k3s-gpu-worker (NVIDIA-A100-80GB): 4` et `k3s-gpu-worker-secondary (Tesla-T4): 2` apparaissent ; `train-on-a100` est placé sur `k3s-gpu-worker` et `inference-on-t4-or-l4` sur `k3s-gpu-worker-secondary`.
- **Nettoyage :** `kubectl delete -f workloads/heterogeneous-example.yaml --ignore-not-found`

---

## Réinitialisation rapide en cas de blocage pendant la démo

Si un scénario précédent n'a pas été supprimé avant le suivant :
```powershell
kubectl delete jobs,deployments,pods,resourcequotas -n team-datascience --all
kubectl delete jobs,deployments,pods,resourcequotas -n team-vision --all
kubectl delete jobs,deployments,pods,resourcequotas -n team-inference --all
```
