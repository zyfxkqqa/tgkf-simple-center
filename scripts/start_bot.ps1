$projectRoot = Split-Path -Parent $PSScriptRoot
$python = 'C:\Users\Administrator\AppData\Local\Programs\Python\Python311\python.exe'
$logsDir = Join-Path $projectRoot 'logs'

if (-not (Test-Path $logsDir)) {
    New-Item -ItemType Directory -Path $logsDir -Force | Out-Null
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$stdoutLog = Join-Path $logsDir "bot-$stamp.out.log"
$stderrLog = Join-Path $logsDir "bot-$stamp.err.log"

$proc = Start-Process `
    -FilePath $python `
    -ArgumentList 'app.py' `
    -WorkingDirectory $projectRoot `
    -WindowStyle Hidden `
    -RedirectStandardOutput $stdoutLog `
    -RedirectStandardError $stderrLog `
    -PassThru

Write-Host "Bot started"
Write-Host "PID: $($proc.Id)"
Write-Host "STDOUT: $stdoutLog"
Write-Host "STDERR: $stderrLog"
