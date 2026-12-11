# Local full-stack guide

This branch integrates the existing React UI, agentic FastAPI router, GenAI/RAG module,
synthetic-trained LinUCB remediation policy, and MLOps stack. Demo responses are always marked
simulated. The real mode never silently falls back to a mocked LLM response.

## Prerequisites (Windows)

- Windows 10/11, Docker Desktop with the WSL2 backend, Git, and PowerShell 7.
- Demo: 4 GB free RAM and about 4 GB disk.
- Local AI: 8 GB RAM recommended; the default `qwen2.5:1.5b` is CPU-friendly.
- Full stack: 12-16 GB RAM and about 12 GB disk. Airflow is intentionally optional.

Copy the development configuration:

```powershell
Copy-Item .env.example .env
```

The browser uses `student-local-development-token`. It is a local pseudonymous test token,
not production authentication.

## Normal application: one command

```powershell
docker compose --profile demo up --build
```

Open http://localhost:5173 and enter `student-local-development-token`. The demo uses deterministic
mock RAG/GenAI adapters and the real local LinUCB service in frozen-inference mode. It requires no
model download, cloud account, or secret; simulated content remains labelled as simulated.

Stop it safely with:

```powershell
docker compose --profile demo down
```

Do not add `-v` unless you deliberately want to delete persisted indexes and learner state.

## Real local AI and sample course

Prepare Ollama once, then index the committed TXT course:

```powershell
docker compose --profile local-ai up -d ollama
docker compose --profile local-ai exec ollama ollama pull qwen2.5:1.5b
docker compose --profile local-ai build
.\scripts\init_sample_course.ps1
docker compose --profile local-ai up
```

Use the `course_id` printed by `tuteur docs` in the UI. Retrieval and generation are both filtered
by that document id. Chroma, SQLite data, Ollama models, Hugging Face cache, and pipeline artifacts
use named volumes and survive restarts.

For fully offline use, download once while online:

- Ollama model `qwen2.5:1.5b` (`ollama_data` volume).
- Hugging Face `intfloat/multilingual-e5-small`, tokenizer, and runtime files (`model_cache` volume).
- Docker images and Python/npm dependencies used by the chosen profile.

An external OpenAI-compatible server is optional. Set `LLM_BASE_URL`, `LLM_MODEL`, and
`LLM_API_KEY` explicitly; no cloud provider is selected implicitly.

## Observability and full MLOps

Application plus monitoring:

```powershell
docker compose --profile local-ai --profile observability up --build
```

Everything, including Airflow:

```powershell
docker compose --profile full up --build
```

Airflow is manual-trigger only. Put PDF, Markdown, or TXT courses in
`orchestration/shared/inputs`, then trigger `rag_pipeline_demo`. Its Chroma index and manifests are
written to the shared `pipeline_artifacts` volume used by the application. Real runs log only
computed metrics and are tagged `is_simulated: false`; the legacy synthetic RAG/RL demos remain
separately labelled.

Service URLs:

| Service | URL | Local credentials |
| --- | --- | --- |
| Student UI | http://localhost:5173 | student token above |
| FastAPI/OpenAPI | http://localhost:8000/docs | bearer token for `/api/v1` |
| LinUCB RL service | http://localhost:8001/ready | none; localhost only |
| Health / readiness | http://localhost:8000/health / http://localhost:8000/ready | none |
| MLflow | http://localhost:5000 | none |
| Airflow | http://localhost:8080 | airflow / airflow |
| Prometheus | http://localhost:9090 | none |
| Grafana | http://localhost:3000 | admin / admin |
| Ollama | http://localhost:11434 | none; localhost only |

## Tests

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,mlops]" -e .\backend\agentic
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check app src backend tests orchestration
Push-Location frontend
npm.cmd ci
npm.cmd test
npm.cmd run build
Pop-Location
docker compose --profile demo config --quiet
```

The real LLM test is opt-in because it downloads models and is not suitable for ordinary CI.

## GitHub Actions deployment policy

CI, tests, Docker builds, and GHCR publishing remain automated. Remote deployment is disabled by
default because this project does not currently require a staging or production server:

- `ENABLE_STAGING=true` enables the staging job and requires the `STAGING_HOST`, `STAGING_USER`,
  and `STAGING_SSH_KEY` repository secrets.
- `ENABLE_PRODUCTION=true` enables the production job for a manual production dispatch and
  requires `PROD_HOST`, `PROD_USER`, `PROD_SSH_KEY`, and `PROD_DOMAIN`. The existing staging-first
  dependency is preserved, so production promotion also requires staging to be enabled and pass.

Unset variables (or values other than the exact lowercase string `true`) leave the jobs visibly
skipped. If deployment is enabled without its required configuration, the job fails immediately
with the names of the missing secrets; it never reports a dummy deployment success.

## DVC bootstrap

The demo does not depend on a developer-specific DVC remote: its sample course is committed.
To create a local-only DVC remote and publish the small catalog pointer:

```powershell
.\scripts\bootstrap_dvc.ps1
```

Do not put student data, generated model caches, PDFs containing personal information, or large
model binaries in Git/DVC.

## Troubleshooting

- `course_id` returns no content: run `tuteur docs` and use the exact indexed id.
- First real request is slow: E5 and Ollama are warming up; inspect `/ready` and container logs.
- `npm.ps1 cannot be loaded`: use `npm.cmd` as shown above.
- Port collision: change `API_PORT`, `FRONTEND_PORT`, or service ports in `.env`.
- Low memory: use demo/local-ai only; do not start `full`.
- Reset only the app containers with `docker compose down`; `down -v` irreversibly deletes volumes.
