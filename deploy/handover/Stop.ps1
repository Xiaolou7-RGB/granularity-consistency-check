. "$PSScriptRoot\Common.ps1"
Assert-Docker
if (-not (Test-Path -LiteralPath $script:EnvironmentFile)) { Write-Host 'This package has not been started.'; exit 0 }
Invoke-Compose stop
Write-Host 'Stopped. The database and uploaded task files are retained.'
