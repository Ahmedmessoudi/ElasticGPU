# Discours de présentation & scénario de démo (5 à 8 minutes)

> **Durée cible :** ~6 min 30 s (marge confortable dans le créneau de **5 à 8 minutes**).
> **Avant de passer devant le professeur :**
> 1. Lancer `docker compose up -d` et vérifier que `bootstrap` a terminé (`exited with code 0`).
> 2. Ouvrir 2 fenêtres côte à côte : **PowerShell** (avec `$env:KUBECONFIG = "$PWD\.kube\kubeconfig.yaml"`) et **Grafana** (`http://localhost:3000`, dashboard *ElasticGPU*).
> 3. S'assurer qu'aucun scénario précédent ne tourne encore dans les namespaces d'équipes.

---

## 1. Introduction : Contexte & Problématique (`0:00 – 1:15`)

> *« Bonjour Monsieur/Madame. Aujourd'hui je vais vous présenter mon mini-projet sur **la mutualisation et l'allocation dynamique des ressources GPU sur Kubernetes avec NVIDIA KAI Scheduler**. »*
>
> *« Dans une infrastructure universitaire ou un data center partagé, les GPU sont des ressources rares et très coûteuses énergétiquement. Par défaut, Kubernetes fonctionne en allocation statique : une équipe réserve des GPU entiers via des quotas fixes. En pratique, cela crée trois problèmes majeurs :*
> 1. *des GPU restent bloqués et inutilisés dans une équipe pendant que d'autres équipes attendent en file ;*
> 2. *des charges légères — comme une API d'inférence ou un notebook Jupyter — monopolisent un GPU entier pour une petite fraction de calcul ou de VRAM ;*
> 3. *enfin, les entraînements distribués multi-GPU risquent des interblocages s'ils ne démarrent pas tous leurs workers ensemble. »*
>
> *« L'objectif du projet est donc de mettre en place une solution portable — testable localement et prête pour le data center de la faculté — qui augmente le taux d'utilisation GPU, réduit le temps d'attente, garantit l'équité entre équipes et mesure l'efficacité en GPU-heures et en énergie (`kWh`). »*

---

## 2. Architecture & Choix technologiques (`1:15 – 2:30`)

*(Montrer rapidement le schéma dans [docs/rapport.md](rapport.md) ou le dashboard Grafana déjà ouvert.)*

> *« Sur le plan technique, j'ai choisi **NVIDIA KAI Scheduler** — l'ordonnanceur open source issu de Run:ai — car il ne nécessite aucune licence tout en offrant exactement les mêmes API de queues hiérarchiques, de préemption, de fractionnement GPU et de gang scheduling. »*
>
> *« Pour rester indépendant du fournisseur matériel avant le déploiement sur le data center de la faculté, toute la stack tourne ici en local dans **Docker Compose** avec un vrai cluster Kubernetes **`k3s`** et le **`fake-gpu-operator`**, qui simule 4 GPU `NVIDIA-A100-80GB` (et peut même simuler des nœuds hétérogènes, par exemple A100 + Tesla T4). Pour passer sur un vrai cluster GPU, on remplace simplement `fake-gpu-operator` par le **NVIDIA GPU Operator** officiel sans changer nos manifests applicatifs. »*
>
> *« Enfin, pour l'observabilité en temps réel, un exportateur Python interroge l'API Kubernetes toutes les 5 secondes et alimente **Prometheus** et **Grafana**, en classant automatiquement les pods par équipe et par catégorie (`training`, `inference`, `notebook` vs infrastructure). »*

---

## 3. Démonstration en direct (`2:30 – 6:30`)

### Étape A — État initial du cluster et des queues (`2:30 – 3:00`)

*(Exécuter dans PowerShell :)*
```powershell
kubectl get nodes -o custom-columns='NAME:.metadata.name,PRODUCT:.metadata.labels.nvidia\.com/gpu\.product,GPUS:.status.allocatable.nvidia\.com/gpu'
kubectl get queues.scheduling.run.ai -A
```

> *« Comme vous le voyez ici et en haut de Grafana, le cluster `k3s` est `Ready`, nous avons 4 GPU disponibles et 3 équipes rattachées à la queue parente `department-ai` : `team-datascience` avec 2 GPU garantis, `team-vision` avec 1 GPU et `team-inference` avec 1 GPU. »*

---

### Étape B — Sur-quota dynamique : S1 (`3:00 – 3:50`)

*(Exécuter :)*
```powershell
kubectl apply -f manifests/40-scenarios/s1-overquota.yaml
kubectl get pods -n team-datascience
```

> *« Dans ce premier test (scénario S1), `team-datascience` lance 4 jobs d'entraînement alors que son quota garanti n'est que de 2 GPU. Avec un quota statique Kubernetes classique, 2 jobs seraient bloqués. Ici, comme `team-vision` et `team-inference` sont inactifs, KAI Scheduler autorise le **sur-quota** : les 4 pods passent `Running` en même temps. Sur Grafana, on voit l'allocation GPU monter à **100 %** et la courbe `team-datascience (alloué)` passer à **4** au-dessus de son quota de 2. »*

*(Nettoyer avant l'étape C :)*
```powershell
kubectl delete -f manifests/40-scenarios/s1-overquota.yaml --ignore-not-found
```

---

### Étape C — Réclamation de quota et Préemption : S2 (`3:50 – 5:00`)

*(Exécuter :)*
```powershell
kubectl apply -f manifests/40-scenarios/s2-preemption-phase1.yaml
```
*(Attendre ~8 secondes que les 4 fillers tournent, montrer Grafana à 100 %, puis lancer :)*
```powershell
kubectl apply -f manifests/40-scenarios/s2-preemption-phase2.yaml
kubectl get pods -n team-datascience -n team-vision -l elasticgpu/scenario=s2
```

> *« Que se passe-t-il si une autre équipe a besoin de ses GPU pendant ce sur-quota ? `team-datascience` occupe les 4 GPU avec des jobs de remplissage de priorité faible (`50`, préemptibles). Maintenant, `team-vision` soumet un job prioritaire (`125`, non préemptible) pour réclamer son quota garanti de 1 GPU. »*
>
> *« Immédiatement, KAI Scheduler **préempte** l'un des pods en sur-quota de `team-datascience` et ordonnance le job de `team-vision`. Sur Grafana, on voit `team-datascience` redescendre de 4 à 3 GPU et `team-vision` passer à 1 GPU : le SLA des quotas garantis est respecté. »*

*(Nettoyer avant l'étape D :)*
```powershell
kubectl delete -f manifests/40-scenarios/s2-preemption-phase2.yaml --ignore-not-found
kubectl delete -f manifests/40-scenarios/s2-preemption-phase1.yaml --ignore-not-found
```

---

### Étape D — Fractionnement GPU & Charge mixte : S3 / S4 (`5:00 – 5:50`)

*(Exécuter S3 ou S4 — ici S3 est très visuel en 30 secondes :)*
```powershell
kubectl apply -f manifests/40-scenarios/s3-fractional.yaml
kubectl get pods -n team-inference
```

> *« Troisième mécanisme : le **fractionnement GPU**. Ici `team-inference` déploie 4 services d'inférence demandant chacun `gpu-fraction: "0.25"`. Au lieu de consommer 4 GPU entiers, les 4 pods sont co-localisés sur **un seul GPU** (`4 × 0,25 = 1`). Dans Grafana, le panneau *Pods Workloads par catégorie* affiche bien 4 pods `inference` actifs alors que la consommation GPU de l'équipe reste exactement à `1` dans le tableau détaillé. »*

*(Nettoyer :)*
```powershell
kubectl delete -f manifests/40-scenarios/s3-fractional.yaml --ignore-not-found
```

---

### Étape E — Gang scheduling & Benchmark automatisé (`5:50 – 6:30`)

*(Optionnel en live si le temps le permet : lancer `s5-gang.yaml` et montrer `kubectl get podgroups.scheduling.run.ai -A`, OU montrer directement les scripts/résultats du benchmark.)*

```powershell
kubectl apply -f manifests/40-scenarios/s5-gang.yaml
kubectl get pods -A -l elasticgpu/scenario=s5
kubectl get podgroups.scheduling.run.ai -A
```

> *« Enfin, pour les jobs distribués (scénario S5), un job bloqueur occupe 3 GPU sur 4. Le job distribué à 2 workers génère automatiquement un `PodGroup` (`minMember: 2`) : les deux pods attendent ensemble qu'il y ait 2 GPU libres pour éviter tout interblocage, puis démarrent simultanément. »*
>
> *« Tous ces scénarios (S0 à S5) sont automatisés par un script de benchmark Python qui répète chaque test 3 fois, collecte les métriques réelles et génère les graphiques comparatifs (taux d'utilisation, temps d'attente, débit et énergie en `kWh`). »*

*(Nettoyer après la démo :)*
```powershell
kubectl delete -f manifests/40-scenarios/s5-gang.yaml --ignore-not-found
```

---

## 4. Conclusion, limites et perspectives (`6:30 – 7:15`)

> *« En conclusion, la mutualisation dynamique avec KAI Scheduler permet d'éliminer le gaspillage des quotas statiques tout en protégeant les équipes prioritaires par préemption et en densifiant l'inférence par fractionnement. »*
>
> *« Deux limites principales sont à prendre en compte en production :*
> 1. *le fractionnement logiciel par défaut (`NonMemoryEnforced`) n'isole pas strictement la VRAM — sur de vrais GPU, il faut activer `HamiCore` ou le partitionnement matériel **MIG** sur A100/H100 ;*
> 2. *les jobs préemptibles doivent sauvegarder régulièrement des **checkpoints** sur stockage persistant pour ne pas perdre leur progression lors d'une éviction. »*
>
> *« La solution est prête à être basculée sur un cluster GPU physique du data center de la faculté dès qu'un accès `kubeconfig` est disponible. Merci de votre attention, je suis prêt pour vos questions. »*

---

## Annexe : Réponses rapides aux questions probables du professeur

- **« Pourquoi KAI Scheduler plutôt que Kubernetes par défaut ou Slurm ? »**
  Kubernetes seul ne gère ni les files multi-équipes, ni l'over-quota avec préemption, ni le gang scheduling natif ni le fractionnement GPU. Slurm est excellent en HPC pur mais n'unifie pas les microservices d'inférence cloud-native et les notebooks conteneurisés comme Kubernetes + KAI.
- **« Est-ce que ça fonctionne avec de vrais GPU différents (ex. T4 et A100) ? »**
  Oui : sur un cluster réel, le GPU Operator labellise chaque nœud (`nvidia.com/gpu.product`), les workloads ciblent le modèle souhaité (`nodeSelector` / `nodeAffinity`), et nous avons déjà un profil Docker Compose `heterogeneous` qui valide ce comportement sur deux nœuds (`A100` + `Tesla-T4`).
- **« Que mesure la simulation vs un vrai cluster ? »**
  La simulation (`k3s` + `fake-gpu-operator`) exécute le **vrai** API server Kubernetes et le **vrai** KAI Scheduler : les temps d'attente, emprunts over-quota, préemptions et gang scheduling sont réels. Seules les métriques matérielles CUDA/DCGM (utilisation SM, VRAM réelle) nécessitent un cluster équipé de GPU physiques.
