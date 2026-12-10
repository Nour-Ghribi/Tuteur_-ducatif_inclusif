"""Offline evaluation of the frozen LinUCB checkpoint on explicitly synthetic contexts."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from tuteur.adaptive.policy import LinUCBPolicy
from tuteur.adaptive.synthetic import generate_contexts, recovery_probabilities


def evaluate(checkpoint: str, config_path: str, output_dir: str) -> str:
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    policy = LinUCBPolicy.load(checkpoint)
    contexts = generate_contexts(config["evaluation_contexts"], config["evaluation_seed"])
    recovery = recovery_probabilities(contexts)
    utilities = recovery - np.asarray(config["action_costs"])[None, :]
    actions = np.asarray(
        [policy.model.select(policy.scaler.transform(row), explore=True) for row in contexts]
    )
    selected = utilities[np.arange(len(actions)), actions]
    report = {
        "evaluation_kind": "synthetic_offline",
        "synthetic": True,
        "educational_improvement_claimed": False,
        "policy_version": policy.metadata["policy_version"],
        "provenance": policy.metadata["provenance"],
        "contexts": len(actions),
        "expected_synthetic_utility": float(selected.mean()),
        "mean_synthetic_regret": float((utilities.max(axis=1) - selected).mean()),
        "action_distribution": [float((actions == index).mean()) for index in range(5)],
        "created_at": datetime.now(UTC).isoformat(),
    }
    destination = Path(output_dir) / "rl_policy_evaluation.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return str(destination)


def log_and_publish(
    report_path: str, root: str, run_id: str, tracking_uri: str, experiment: str
) -> str:
    import mlflow

    report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=f"rl-offline-{run_id}") as active:
        mlflow.set_tags(
            {
                "pipeline": "rl_policy_evaluation",
                "data_kind": "synthetic_offline",
                "provenance": report["provenance"],
                "educational_improvement_claimed": "false",
            }
        )
        mlflow.log_params(
            {"policy_version": report["policy_version"], "contexts": report["contexts"]}
        )
        mlflow.log_metrics(
            {
                "expected_synthetic_utility": report["expected_synthetic_utility"],
                "mean_synthetic_regret": report["mean_synthetic_regret"],
            }
        )
        mlflow.log_artifact(report_path, artifact_path="rl_offline_evaluation")
        mlflow_run_id = active.info.run_id
    manifest = {
        "pipeline": "rl_policy_evaluation",
        "airflow_run_id": run_id,
        "created_at": report["created_at"],
        "status": "produced",
        "mlflow_run_id": mlflow_run_id,
        "policy_version": report["policy_version"],
        "metrics": {
            "expected_synthetic_utility": report["expected_synthetic_utility"],
            "mean_synthetic_regret": report["mean_synthetic_regret"],
        },
        "artifacts": {"evaluation": str(Path(report_path).resolve())},
        "is_simulated": True,
    }
    destination = Path(root) / "registry" / "rl" / "latest.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return str(destination)
