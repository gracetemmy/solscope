# Adds (or with -Remove, deletes) two scheduled tasks for the current Windows user. No administrator rights needed.
#   SOLSCOPE collector  starts the collector and local site one minute after you log in, in a minimised window
#   SOLSCOPE publish    refreshes the public site every hour while the PC is on (log: logs\publish.log)
param([switch]$Remove)
$root = Split-Path $PSScriptRoot -Parent
$names = "SOLSCOPE collector", "SOLSCOPE publish"
foreach ($n in $names) { Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false }
if ($Remove) { "Removed: $($names -join ', ')"; return }

$me = "$env:USERDOMAIN\$env:USERNAME"
$who = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
$set = @{ AllowStartIfOnBatteries = $true; DontStopIfGoingOnBatteries = $true; StartWhenAvailable = $true; MultipleInstances = "IgnoreNew" }

$login = New-ScheduledTaskTrigger -AtLogOn -User $me
$login.Delay = "PT1M"
$run = New-ScheduledTaskAction -Execute "cmd.exe" -Argument '/c start "SOLSCOPE" /min start_solscope.bat auto' -WorkingDirectory $root
Register-ScheduledTask -TaskName $names[0] -Action $run -Trigger $login -Principal $who `
  -Settings (New-ScheduledTaskSettingsSet @set -ExecutionTimeLimit ([TimeSpan]::Zero)) | Out-Null

$hourly = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(60) -RepetitionInterval (New-TimeSpan -Hours 1)
$pub = New-ScheduledTaskAction -Execute "$root\.venv\Scripts\pythonw.exe" -Argument "-m scripts.publish_site --auto" -WorkingDirectory $root
Register-ScheduledTask -TaskName $names[1] -Action $pub -Trigger $hourly -Principal $who `
  -Settings (New-ScheduledTaskSettingsSet @set -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 40)) | Out-Null
Get-ScheduledTask -TaskName "SOLSCOPE*" | Select-Object TaskName, State
