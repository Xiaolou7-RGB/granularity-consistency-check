$ErrorActionPreference = 'Stop'
$script:PackageRoot = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $script:PackageRoot
$script:Delivery = Get-Content -LiteralPath (Join-Path $script:PackageRoot 'delivery.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$script:EnvironmentFile = Join-Path $script:PackageRoot '.env'

function Assert-Docker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Install Docker Desktop first. See README_CN.md.' }
    $dockerInfo = & docker info --format '{{json .}}' 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop, wait until the engine is running, then retry.' }
    $dockerState = $dockerInfo | ConvertFrom-Json
    if ($dockerState.OSType -ne 'linux') { throw 'Docker Desktop must use Linux containers.' }
    if ($dockerState.Architecture -notin @('x86_64', 'amd64')) { throw 'This package requires an x64 computer.' }
    & docker compose version | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose is unavailable.' }
}

function Invoke-Compose {
    & docker compose --project-name $script:Delivery.compose_project --env-file $script:EnvironmentFile -f (Join-Path $script:PackageRoot 'compose.yaml') @args
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose failed. See its message above.' }
}

function Assert-PackageFiles {
    param([switch]$IncludeImages)
    $manifest = Get-Content -LiteralPath (Join-Path $script:PackageRoot 'checksums.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($entry in $manifest.files) {
        if (-not $IncludeImages -and $entry.path.StartsWith('images/')) { continue }
        $target = Join-Path $script:PackageRoot $entry.path
        if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { throw "Missing package file: $($entry.path)" }
        $actual = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $entry.sha256) { throw "Package file changed or damaged: $($entry.path)" }
    }
    Write-Host 'Package file checksums verified.'
}

function Initialize-Deployment {
    param([int]$Port = 8000)
    if (Test-Path -LiteralPath $script:EnvironmentFile) { return }
    if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Port must be between 1024 and 65535.' }
    $password = ([guid]::NewGuid().ToString('N')) + ([guid]::NewGuid().ToString('N'))
    $rootPassword = ([guid]::NewGuid().ToString('N')) + ([guid]::NewGuid().ToString('N'))
    $content = @(
        "APP_PORT=$Port",
        "MYSQL_PASSWORD=$password",
        "MYSQL_ROOT_PASSWORD=$rootPassword",
        "HANDOVER_APP_IMAGE=$($script:Delivery.images.app.tag)",
        "HANDOVER_DB_IMAGE=$($script:Delivery.images.db.tag)"
    ) -join "`r`n"
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($script:EnvironmentFile, $content + "`r`n", $encoding)
}

function Get-AppPort {
    $line = Get-Content -LiteralPath $script:EnvironmentFile | Where-Object { $_ -match '^APP_PORT=\d+$' } | Select-Object -First 1
    if (-not $line) { throw 'APP_PORT is missing from .env.' }
    return [int]($line -replace '^APP_PORT=', '')
}
