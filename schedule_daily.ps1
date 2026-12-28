# Runs update.bat every day at 06:00 UTC (2pm in Singapore, 1am Eastern in winter).
# A late game still being played is picked up the next day.
# If the computer is off or asleep, the update runs as soon as it is back on.
# Remove with:  Unregister-ScheduledTask -TaskName HoopChem
$bat = Join-Path $PSScriptRoot 'update.bat'
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"`"$bat`"`"" -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Daily -At '06:00'
$trigger.StartBoundary = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'06:00:00'Z'")
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName 'HoopChem' -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName 'HoopChem' | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime
