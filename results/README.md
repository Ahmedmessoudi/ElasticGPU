# Résultats bruts et synthèses (`results/`)

Conformément à la règle du projet (**ne présenter aucun chiffre qui n'a pas été mesuré**), ce dossier ne contient pas de données simulées pré-remplies.

Lorsque vous exécutez le benchmark sur votre cluster Docker Compose `k3s` ou sur le cluster de la faculté :

```bash
# Via Docker Compose :
docker-compose --profile benchmark run --rm benchmark-runner

# Ou directement en Python :
python scripts/benchmark/run_scenarios.py --kubeconfig .kube/kubeconfig.yaml --manifests-dir manifests/40-scenarios --results-dir results --repeats 3
python scripts/benchmark/analyze_results.py --raw-csv results/raw_runs.csv --results-dir results
```

Les fichiers suivants seront générés automatiquement ici :

- `raw_runs.csv` : mesures brutes par scénario et par répétition (`makespan_sec`, `avg_queue_time_sec`, `allocated_gpu_util_pct`, `dcgm_gpu_util_pct`, `preemption_events`, `throughput_pods_per_hour`, `gpu_hours_allocated`, `gpu_hours_per_completed_pod`, `estimated_energy_kwh`).
- `pod_events.csv` : détail horodaté de chaque pod (`queue_time_sec`, `run_duration_sec`, `gpu_requested`, `phase`).
- `summary.csv` / `summary.json` : moyennes et écarts-types agrégés par scénario.
- `fig_utilization.png`, `fig_queue_time.png`, `fig_efficiency_comparison.png` : graphiques comparatifs générés par `analyze_results.py`.
