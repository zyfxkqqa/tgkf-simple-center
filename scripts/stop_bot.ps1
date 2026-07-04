$projectRoot = Split-Path -Parent $PSScriptRoot

$targets = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq 'python.exe' -and $_.CommandLine -like '*tgkf_simple_center*app.py*'
}

if (-not $targets) {
    Write-Host 'No tgkf_simple_center bot process found.'
    exit 0
}

foreach ($proc in $targets) {
    Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "Stopped PID $($proc.ProcessId)"
}
