"""
Analyse statistique et génération des graphiques à partir des mesures brutes results/raw_runs.csv.
Produit :
  - results/summary.csv
  - results/summary.json
  - results/fig_utilization.png
  - results/fig_queue_time.png
  - results/fig_efficiency_comparison.png
"""

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd


def generate_analysis(raw_csv: Path, results_dir: Path):
    if not raw_csv.exists():
        raise FileNotFoundError(
            f"Fichier introuvable : {raw_csv}. Exécutez d'abord run_scenarios.py pour collecter des mesures réelles."
        )

    df = pd.read_csv(raw_csv)
    if df.empty:
        raise ValueError("Le fichier raw_runs.csv est vide.")

    numeric_cols = [
        "makespan_sec",
        "avg_queue_time_sec",
        "avg_run_duration_sec",
        "allocated_gpu_util_pct",
        "preemption_events",
        "throughput_pods_per_hour",
        "gpu_hours_allocated",
        "gpu_hours_per_completed_pod",
        "estimated_energy_kwh",
    ]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    grouped = (
        df.groupby("scenario", sort=False)
        .agg(
            repeats=("repeat", "count"),
            util_mean_pct=("allocated_gpu_util_pct", "mean"),
            util_std_pct=("allocated_gpu_util_pct", "std"),
            queue_mean_sec=("avg_queue_time_sec", "mean"),
            makespan_mean_sec=("makespan_sec", "mean"),
            throughput_mean_jph=("throughput_pods_per_hour", "mean"),
            preemptions_total=("preemption_events", "sum"),
            gpu_hours_mean=("gpu_hours_allocated", "mean"),
            energy_mean_kwh=("estimated_energy_kwh", "mean"),
        )
        .reset_index()
        .round(4)
    )

    summary_csv = results_dir / "summary.csv"
    summary_json = results_dir / "summary.json"
    grouped.to_csv(summary_csv, index=False)
    grouped.to_json(summary_json, orient="records", indent=2)

    # Graphique 1 : Taux d'utilisation GPU moyen (%)
    plt.figure(figsize=(8, 4.5))
    plt.bar(grouped["scenario"].str.upper(), grouped["util_mean_pct"].fillna(0), yerr=grouped["util_std_pct"].fillna(0), capsize=4, color="#2b6cb0")
    plt.ylim(0, 105)
    plt.ylabel("Utilisation GPU allouée (%)")
    plt.title("Taux d'utilisation GPU moyen par scénario")
    plt.grid(axis="y", linestyle="--", alpha=0.4)
    plt.tight_layout()
    plt.savefig(results_dir / "fig_utilization.png", dpi=150)
    plt.close()

    # Graphique 2 : Temps d'attente moyen en file (s)
    plt.figure(figsize=(8, 4.5))
    plt.bar(grouped["scenario"].str.upper(), grouped["queue_mean_sec"].fillna(0), color="#dd6b20")
    plt.ylabel("Temps d'attente moyen (s)")
    plt.title("Temps d'attente avant ordonnancement par scénario")
    plt.grid(axis="y", linestyle="--", alpha=0.4)
    plt.tight_layout()
    plt.savefig(results_dir / "fig_queue_time.png", dpi=150)
    plt.close()

    # Graphique 3 : Débit (pods/h) vs Énergie estimée (kWh)
    fig, ax1 = plt.subplots(figsize=(8, 4.5))
    ax1.bar(grouped["scenario"].str.upper(), grouped["throughput_mean_jph"].fillna(0), color="#2f855a", alpha=0.85, label="Débit (pods/h)")
    ax1.set_ylabel("Débit (pods / heure)", color="#2f855a")
    ax2 = ax1.twinx()
    ax2.plot(grouped["scenario"].str.upper(), grouped["energy_mean_kwh"].fillna(0), color="#c53030", marker="o", linewidth=2, label="Énergie estimée (kWh)")
    ax2.set_ylabel("Énergie estimée (kWh)", color="#c53030")
    plt.title("Débit utile vs Consommation énergétique par scénario")
    fig.tight_layout()
    plt.savefig(results_dir / "fig_efficiency_comparison.png", dpi=150)
    plt.close()

    print(f"Synthèse générée : {summary_csv}, {summary_json} et 3 graphiques PNG dans {results_dir}")
    print(json.dumps(grouped.to_dict(orient="records"), indent=2))


def main():
    default_results = "/results" if Path("/results").exists() else str(Path(__file__).resolve().parents[2] / "results")
    parser = argparse.ArgumentParser(description="Analyse les résultats bruts du benchmark ElasticGPU.")
    parser.add_argument("--raw-csv", default=str(Path(default_results) / "raw_runs.csv"))
    parser.add_argument("--results-dir", default=default_results)
    args = parser.parse_args()
    generate_analysis(Path(args.raw_csv), Path(args.results_dir))


if __name__ == "__main__":
    main()
