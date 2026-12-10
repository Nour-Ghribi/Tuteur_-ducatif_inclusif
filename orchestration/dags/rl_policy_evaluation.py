"""Manual offline evaluation DAG for the frozen synthetic-trained LinUCB checkpoint."""

from __future__ import annotations

import os
from datetime import UTC, datetime

from airflow.sdk import dag, get_current_context, task
from tuteur_pipelines import rl_policy_evaluation


@dag(
    dag_id="rl_policy_evaluation",
    schedule=None,
    start_date=datetime(2026, 1, 1, tzinfo=UTC),
    catchup=False,
    tags=["rl", "offline", "synthetic-provenance"],
)
def build_rl_policy_evaluation():
    @task
    def evaluate() -> str:
        context = get_current_context()
        root = os.environ["PIPELINE_SHARED_DIR"]
        return rl_policy_evaluation.evaluate(
            "/opt/tuteur/models/linucb_demo_v1.json",
            "/opt/tuteur/configs/linucb_demo_v1.json",
            f"{root}/runs/rl/{context['run_id']}",
        )

    @task
    def publish(report_path: str) -> str:
        context = get_current_context()
        return rl_policy_evaluation.log_and_publish(
            report_path,
            os.environ["PIPELINE_SHARED_DIR"],
            str(context["run_id"]),
            os.environ["MLFLOW_TRACKING_URI"],
            os.getenv("MLFLOW_EXPERIMENT_NAME", "tuteur-rl-offline"),
        )

    publish(evaluate())


build_rl_policy_evaluation()
