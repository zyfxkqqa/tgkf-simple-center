$targets = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq 'python.exe' -and $_.CommandLine -like '*tgkf_simple_center*app.py*'
}

if (-not $targets) {
    Write-Host 'Bot is not running.'
    exit 0
}

$targets | Select-Object ProcessId, Name, CommandLine
