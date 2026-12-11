param([int]$Port = 8000, [switch]$NoBrowser)
. "$PSScriptRoot\Common.ps1"
Assert-Docker
Assert-PackageFiles
Initialize-Deployment -Port $Port
$loadImages = $false
foreach ($image in @($script:Delivery.images.app, $script:Delivery.images.db)) {
    $actualId = & docker image ls --no-trunc --quiet $image.tag
    if ($LASTEXITCODE -ne 0 -or $actualId -ne $image.id) { $loadImages = $true }
}
if ($loadImages) {
    Assert-PackageFiles -IncludeImages
    Write-Host 'Loading the offline images. The first start can take several minutes...'
    & docker load --input (Join-Path $script:PackageRoot 'images\runtime-images.tar')
    if ($LASTEXITCODE -ne 0) { throw 'Offline image loading failed.' }
}
foreach ($image in @($script:Delivery.images.app, $script:Delivery.images.db)) {
    $actualId = & docker image ls --no-trunc --quiet $image.tag
    if ($LASTEXITCODE -ne 0 -or $actualId -ne $image.id) { throw 'Loaded image does not match this package.' }
}
$appPort = Get-AppPort
$occupied = Get-NetTCPConnection -State Listen -LocalPort $appPort -ErrorAction SilentlyContinue
if ($occupied) {
    $runningId = Invoke-Compose ps -q app
    if (-not $runningId) { throw "Port $appPort is occupied. Change APP_PORT in this package's .env and retry." }
}
Invoke-Compose up --detach --wait --wait-timeout 360
$address = "http://127.0.0.1:$appPort"
$health = Invoke-RestMethod -Uri "$address/health" -TimeoutSec 15
if ($health.status -ne 'ok' -or $health.rule_count -ne 72) { throw 'Application health check failed.' }
Write-Host "Ready: $address"
Write-Host 'Upload the two workbooks in the inputs folder. Month: 2026-10.'
if (-not $NoBrowser) { Start-Process $address -WindowStyle Hidden }
