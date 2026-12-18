param(
    [string]$ProjectId = $env:GCP_PROJECT_ID,
    [string]$Region = "us-central1",
    [string]$ServiceName = "rta-backend"
)

if (-not $ProjectId) {
    Write-Error "Set GCP_PROJECT_ID or pass -ProjectId <your-gcp-project-id>"
    exit 1
}

$Image = "gcr.io/$ProjectId/${ServiceName}:latest"

Write-Host "Building container image $Image using backend/Dockerfile..."
gcloud builds submit --project $ProjectId --config - . @"
steps:
  - name: 'gcr.io/cloud-builders/docker'
    args: ['build', '-f', 'backend/Dockerfile', '-t', '$Image', '.']
images: ['$Image']
"@

Write-Host "Deploying $ServiceName to Cloud Run ($Region)..."
gcloud run deploy $ServiceName `
    --project $ProjectId `
    --image $Image `
    --region $Region `
    --platform managed `
    --allow-unauthenticated `
    --port 8000 `
    --min-instances 0 `
    --max-instances 5
