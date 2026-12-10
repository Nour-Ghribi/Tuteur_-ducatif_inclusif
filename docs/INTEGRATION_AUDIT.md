# Integration audit

Audit basis: remote branches fetched on 2026-11-23. `main` contains no files;
`agentic-orchestration-ui` (252 files) is the integration base, with selective imports from
`mlops` (68 files) and `rag-genai-rl-linucb` (154 files).

## Reused implementation

- `src/tuteur`: PyMuPDF PDF/TXT/Markdown ingestion, 800/150 chunking, E5 embeddings, persistent
  ChromaDB, dense/BM25 RRF retrieval, versioned prompts, OpenAI-compatible structured generation,
  citation checks, evaluation, and the real batch pipeline.
- `backend/agentic`: FastAPI router contract, `TutorService`, authentication stub, LangGraph,
  bounded retries, verification loop, safe UI schema, accessibility and telemetry events.
- `frontend`: React/TypeScript/Vite accessible renderer and `/api/v1` client contract.
- `src/tuteur/adaptive`: 19-dimensional state schema, Disjoint LinUCB checkpoint validation,
  A0-A4 strategies, rule fallback, SQLite schema and synthetic-provenance metadata.
- MLOps branch: Compose/Airflow/MLflow/Prometheus/Grafana/OpenTelemetry/Evidently/DVC scaffolding.

## Gaps found and resolved

- The app branch had only a development harness: `app.main` is now the canonical lifecycle owner
  and mounts the existing router plus health, readiness, metrics, and artifact endpoints.
- In-process retrieval filtered by `course_id`, but generation repeated an unfiltered search. All
  answer/quiz/remediation searches now carry the same document filter.
- Issued items and learner history were process-local. Compose mode now uses SQLite stores.
- A0-A4 and general activity recommendations were incorrectly at risk of being conflated. LinUCB
  is connected only to failed-answer remediation; the general recommendation port remains separate.
- The MLOps API and DAGs were synthetic. Synthetic compatibility endpoints remain under
  `/api/v1/demo`; the Airflow RAG DAG calls `tuteur.pipeline`, writes the application-visible
  Chroma volume, logs computed metrics to MLflow, and publishes compatible manifests.
- Compose had no frontend/Ollama and always started heavy services. It now has `demo`, `local-ai`,
  `observability`, and `full` profiles with service-DNS URLs and persistent named volumes.
- Monitoring did not consume agentic events. Safe telemetry now produces bounded Prometheus labels
  and OpenTelemetry event spans; dashboards are provisioned for API, RAG/GenAI, A0-A4 decisions,
  Airflow, and availability.
- The DVC remote pointed at a developer-local directory. The committed sample course is sufficient
  for a fresh demo, and `scripts/bootstrap_dvc.ps1` creates a repository-local remote.

## Explicitly simulated or limited

- Demo mode uses deterministic RAG/GenAI/recommendation/records adapters and marks responses as
  simulated. It is not presented as real AI.
- The bundled LinUCB checkpoint was trained on hypothetical synthetic effects. Inference is real,
  provenance is exposed, and online retraining is disabled.
- General next-activity recommendations use the existing deterministic mock unless an explicit RL
  HTTP service URL is configured. LinUCB is not reused for that incompatible action space.
- Evidently's bundled report remains a labelled synthetic drift demonstration. No production or
  student data is invented.
- Production authentication and multi-instance database coordination are outside this local-first
  branch; development tokens are intentionally rejected outside development/test.
