$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$remotePath = Join-Path $repoRoot ".dvc-storage"
New-Item -ItemType Directory -Force -Path $remotePath | Out-Null
Push-Location $repoRoot
try {
  dvc remote modify local-storage url ../.dvc-storage
  if (Test-Path "data/raw/course_catalog.csv") {
    dvc add data/raw/course_catalog.csv
    dvc push data/raw/course_catalog.csv.dvc
  }
  Write-Host "Local DVC remote bootstrapped at $remotePath"
  Write-Host "The committed sample course remains usable without DVC."
} finally {
  Pop-Location
}
