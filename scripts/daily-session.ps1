# Starts the pipeline, waits for today's run to finish, then shuts it down.
#   powershell -File scripts\daily-session.ps1 -Register   run this at sign-in and at 09:30
#   powershell -File scripts\daily-session.ps1             run it now
# To stop it running by itself: Unregister-ScheduledTask ShelfPrice
param([switch]$Register)

$project = Split-Path -Parent $PSScriptRoot
$taskName = 'ShelfPrice'

if ($Register) {
    $user = "$env:USERDOMAIN\$env:USERNAME"
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    # 09:30 covers a laptop that is only locked or asleep, so never signs in again.
    $triggers = @(
        (New-ScheduledTaskTrigger -AtLogOn -User $user),
        (New-ScheduledTaskTrigger -Daily -At '09:30')
    )
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Days 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers `
        -Principal $principal -Settings $settings -Force -ErrorAction Stop
    return
}

$logDir = Join-Path $project 'data\logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir 'session.log'

function Write-Log($message) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $message" | Out-File $log -Append -Encoding utf8
}

function Test-Docker {
    docker info *> $null
    return $LASTEXITCODE -eq 0
}

# Returns the DAG's runs, or $null while Airflow is not answering.
function Get-Runs($dag) {
    $output = docker compose exec -T airflow airflow dags list-runs $dag -o json 2>$null
    $json = $output | Where-Object { $_ -like '`[*' } | Select-Object -Last 1
    if (-not $json) { return $null }
    $runs = ConvertFrom-Json $json
    return , @($runs)
}

$started = [DateTimeOffset]::UtcNow
# The run belonging to today's date in India: 04:00 UTC, which is 09:30 there.
$day = $started.ToOffset([TimeSpan]::FromHours(5.5)).Date
$due = [DateTimeOffset]::new($day.Year, $day.Month, $day.Day, 4, 0, 0, [TimeSpan]::Zero)
$target = $due.ToString("yyyy-MM-dd'T'HH:mm:sszzz", [Globalization.CultureInfo]::InvariantCulture)
$deadline = $(if ($due -gt $started) { $due } else { $started }).AddHours(6)

Set-Location $project
Write-Log "Session started; waiting for the daily_prices run of $target"

if (-not (Test-Docker)) {
    docker desktop start *> $null
    $giveUp = (Get-Date).AddMinutes(10)
    while (-not (Test-Docker)) {
        if ((Get-Date) -gt $giveUp) { Write-Log 'Docker did not start. Nothing was run.'; exit 1 }
        Start-Sleep 10
    }
}

docker compose up -d airflow dashboard *> $null
if ($LASTEXITCODE -ne 0) { Write-Log 'Could not start the containers. Nothing was run.'; exit 1 }
Write-Log 'Containers are up'

while ($true) {
    if ([DateTimeOffset]::UtcNow -gt $deadline) {
        Write-Log 'Timed out waiting. Everything is left running; check http://localhost:8080'
        exit 1
    }
    Start-Sleep 60

    $daily = Get-Runs 'daily_prices'
    if ($null -eq $daily) { continue }
    $run = $daily | Where-Object { $_.logical_date -eq $target }
    if (-not $run -or $run.state -notin 'success', 'failed') { continue }
    if ($daily | Where-Object { $_.state -in 'queued', 'running' }) { continue }

    # Also wait for a new_books check made after the daily run, so added books get priced.
    $newBooks = Get-Runs 'new_books'
    if ($null -eq $newBooks) { continue }
    if ($newBooks | Where-Object { $_.state -in 'queued', 'running' }) { continue }
    $after = [DateTimeOffset]::Parse($run.end_date)
    if ($started -gt $after) { $after = $started }
    $checked = $newBooks | Where-Object { $_.start_date -and [DateTimeOffset]::Parse($_.start_date) -gt $after }
    if ($checked) { break }
}
Write-Log "daily_prices run finished: $($run.state)"

docker compose stop *> $null
if ($LASTEXITCODE -ne 0) { Write-Log 'Could not stop the containers.'; exit 1 }
Write-Log 'Containers stopped'

$others = docker ps -q
if ($others) {
    Write-Log 'Other containers are running, so Docker Desktop is left open'
} else {
    docker desktop stop *> $null
    Write-Log $(if ($LASTEXITCODE -eq 0) { 'Docker Desktop stopped' } else { 'Could not stop Docker Desktop' })
}
