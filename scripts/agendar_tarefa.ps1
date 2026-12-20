# Cria uma tarefa no Agendador do Windows que roda `m2k run-once` a cada 6 horas.
# Uso: powershell -ExecutionPolicy Bypass -File scripts\agendar_tarefa.ps1
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
$action = New-ScheduledTaskAction -Execute $py -Argument "-m manga2kindle run-once" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 6)
Register-ScheduledTask -TaskName "manga2kindle" -Action $action -Trigger $trigger -Description "Envia volumes novos ao Kindle" -Force
Write-Host "Tarefa 'manga2kindle' criada."
