param(
    [switch]$SkipNotifications
)

$repo = (Resolve-Path (Join-Path $PSScriptRoot "../..")).Path

$python = "C:\Users\heinr\miniconda3\envs\career_compass\python.exe"

$script = Join-Path $PSScriptRoot "run_quarterly.py"

$logDir = Join-Path $repo "ba_quarterly_test/logs"

New-Item -ItemType Directory -Force -Path $logDir | Out-Null

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$log = Join-Path $logDir "quarterly_check_$stamp.log"

"Started: $(Get-Date)" | Tee-Object -FilePath $log

& $python $script --pages 1 2>&1 |
    Tee-Object -FilePath $log -Append

$exitCode = $LASTEXITCODE

"Exit code: $exitCode" | Tee-Object -FilePath $log -Append

$statusLines = @(Get-Content -LiteralPath $log |
    Where-Object { $_ -match '^ETL_STATUS=' })

$status = "ETL_ERROR"

if ($exitCode -eq 0 -and $statusLines.Count -eq 1) {
    switch -CaseSensitive ($statusLines[0]) {
        "ETL_STATUS=NO_UPDATE" {
            $status = "NO_UPDATE"
        }
        "ETL_STATUS=NEW_QUARTER" {
            $status = "NEW_QUARTER"
        }
        "ETL_STATUS=STAGING_READY" {
            $status = "STAGING_READY"
        }
        "ETL_STATUS=ALREADY_PREPARED" {
            $status = "ALREADY_PREPARED"
        }
    }
}

"MONITOR_STATUS=$status" | Tee-Object -FilePath $log -Append

if ($status -eq "ETL_ERROR" -and $exitCode -eq 0) {
    $exitCode = 1
}

$notificationStatus = "NOT_REQUIRED"

if ($status -notin @("NO_UPDATE", "ALREADY_PREPARED")) {
    if ($SkipNotifications) {
        $notificationStatus = "SKIPPED"
    }
    else {
        try {
            Import-Module BurntToast -ErrorAction Stop
            if ($status -eq "NEW_QUARTER") {
                New-BurntToastNotification -Text "Career Compass - New quarterly data available", "New BA Employed data detected. Production data remains unchanged." -ErrorAction Stop | Out-Null
            }
            elseif ($status -eq "STAGING_READY") {
                New-BurntToastNotification -Text "Career Compass - Quarterly staging ready", "New BA Employed data prepared and validated. Production data remains unchanged. Publication pending." -ErrorAction Stop | Out-Null
            }
            else {
                New-BurntToastNotification -Text "Career Compass - Quarterly ETL error", "Please check the ETL log: $log" -ErrorAction Stop | Out-Null
            }
            $notificationStatus = "SENT"
        }
        catch {
            $notificationStatus = "FAILED"
            "Notification error: $($_.Exception.Message)" | Tee-Object -FilePath $log -Append
        }
    }
}

"NOTIFICATION_STATUS=$notificationStatus" | Tee-Object -FilePath $log -Append

exit $exitCode
