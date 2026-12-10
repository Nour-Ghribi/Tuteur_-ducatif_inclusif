import json
from pathlib import Path

import mlflow

from tuteur.pipeline import log_rag_run


def _write(path: Path, payload: dict) -> str:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def test_completed_real_evaluation_is_visible_in_mlflow(tmp_path, monkeypatch):
    run_dir = tmp_path / "runs" / "rag" / "manual"
    run_dir.mkdir(parents=True)
    _write(
        run_dir / "03_chunks.json",
        {"chunk_size": 800, "chunk_overlap": 150, "chunks": []},
    )
    evaluation = _write(
        run_dir / "07_evaluation.json",
        {"retrieval_hit_at_1": 0.5, "retrieval_hit_at_5": 1.0, "citation_validity": 1.0},
    )
    quiz = _write(
        run_dir / "06_quiz.json",
        {
            "generator": "local-test-model",
            "prompts": ["quiz-v1"],
            "reading_level": "standard",
            "quizzes": [],
        },
    )
    index = _write(
        run_dir / "05_vector_index.json",
        {
            "embedding_model": "intfloat/multilingual-e5-small",
            "engine": "chromadb + bm25",
            "search_mode": "hybride",
        },
    )
    monkeypatch.setenv("MLFLOW_ALLOW_FILE_STORE", "true")
    tracking_uri = (tmp_path / "mlruns").as_uri()
    manifest_path = log_rag_run(
        tmp_path, "manual", evaluation, quiz, index, tracking_uri, "rag-real-test"
    )

    experiment = mlflow.get_experiment_by_name("rag-real-test")
    assert experiment is not None
    runs = mlflow.search_runs([experiment.experiment_id])
    assert len(runs) == 1
    assert runs.iloc[0]["tags.data_kind"] == "course"
    assert runs.iloc[0]["metrics.retrieval_hit_at_5"] == 1.0
    assert json.loads(Path(manifest_path).read_text(encoding="utf-8"))["is_simulated"] is False
