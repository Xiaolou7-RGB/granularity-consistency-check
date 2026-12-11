. "$PSScriptRoot\Common.ps1"
Assert-Docker
Assert-PackageFiles -IncludeImages
if (-not (Test-Path -LiteralPath $script:EnvironmentFile)) { throw 'Run Start.cmd first.' }
Invoke-Compose exec -T app python tools/verify_delivery.py --package /handover
Write-Host 'Verification passed: calculations match the original computer.'
