# Étape 7 : Protocole de benchmark et modèle de résultats

## 1. Protocole expérimental

Chaque scénario (**S0** à **S5**) est exécuté **au moins 3 fois** via [scripts/benchmark/run_scenarios.py](../scripts/benchmark/run_scenarios.py), avec nettoyage complet entre chaque répétition.

### Métriques collectées automatiquement

| Métrique | Source | Définition |
|---|---|---|
| `allocated_gpu_util_pct` | API Kubernetes | Fraction moyenne de `nvidia.com/gpu` allouée aux pods `Running` par rapport à la capacité totale du cluster |
| `dcgm_gpu_util_pct` | Prometheus / DCGM | Utilisation SM réelle moyenne (`DCGM_FI_DEV_GPU_UTIL`) sur cluster équipé de GPU physiques + DCGM Exporter |
| `avg_queue_time_sec` | Conditions Pod K8s | Délai `PodScheduled - creationTimestamp` pour les jobs actifs |
| `makespan_sec` | Chronomètre benchmark | Durée totale d'exécution du scénario |
| `throughput_pods_per_hour` | Jobs `Succeeded` | Nombre de pods de calcul terminés rapporté à l'heure |
| `preemption_events` | Events Kubernetes | Nombre d'événements de préemption/éviction enregistrés pendant le run |
| `gpu_hours_allocated` | Calcul GPU-heures | `(avg_allocated_gpus × makespan_sec / 3600)` (en GPU·h) |
| `gpu_hours_per_completed_pod` | Efficacité utile | `gpu_hours_allocated / completed_pods` (plus bas = meilleur rendement) |
| `estimated_energy_kwh` | Estimation énergétique | `gpu_hours_allocated × (GPU_TDP_WATTS / 1000)` (en kWh, sans unité monétaire) |

---

## 2. Commandes d'exécution et de génération des graphiques

```bash
# Option 1 : via Docker Compose (cluster k3s local)
docker-compose up -d
docker-compose --profile benchmark run --rm benchmark-runner

# Option 2 : sur un cluster réel (data center de la faculté)
python scripts/benchmark/run_scenarios.py --manifests-dir manifests/40-scenarios --results-dir results --repeats 3
python scripts/benchmark/analyze_results.py --raw-csv results/raw_runs.csv --results-dir results
```

---

## 3. Tableau récapitulatif des mesures (`results/summary.csv`)

> **Note d'intégrité :** Les valeurs ci-dessous doivent être renseignées uniquement à partir de `results/summary.csv` après exécution réelle sur votre environnement cible.

| Scénario | Répétitions | Utilisation GPU allouée (%) | Temps d'attente moyen (s) | Débit (pods/h) | Préemptions (total) | GPU-heures (GPU·h) | Énergie estimée (kWh) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **S0 — Base statique** | `[3]` | `[mesure]` | `[mesure]` | `[mesure]` | `[0]` | `[mesure]` | `[mesure]` |
| **S1 — Quotas + sur-quota** | `[3]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` |
| **S2 — Préemption** | `[3]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` |
| **S3 — GPU fractionnaire (0,25)** | `[3]` | `[mesure]` | `[mesure]` | `[mesure]` | `[0]` | `[mesure]` | `[mesure]` |
| **S4 — Charge mixte** | `[3]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` |
| **S5 — Gang scheduling** | `[3]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` | `[mesure]` |

---

## 4. Graphiques générés

Une fois `analyze_results.py` exécuté, les figures sont disponibles dans `results/` :
- `results/fig_utilization.png`
- `results/fig_queue_time.png`
- `results/fig_efficiency_comparison.png`
