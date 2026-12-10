$ErrorActionPreference = "Stop"
docker compose --profile local-ai run --rm api-local-ai `
  tuteur ingest /app/shared/inputs/course_demo.txt
Write-Host "Sample course indexed. List its course_id with:"
Write-Host "docker compose --profile local-ai run --rm api-local-ai tuteur docs"
