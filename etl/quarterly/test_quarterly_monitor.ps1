$ErrorActionPreference = "Stop"

$source = Join-Path $PSScriptRoot "run_quarterly_local.ps1"
$root = Join-Path ([System.IO.Path]::GetTempPath()) ("career_compass_monitor_" + [guid]::NewGuid().ToString("N"))
$quarterly = Join-Path $root "etl/quarterly"

$cases = @(
    @{ Name = "NO_UPDATE"; Lines = @("ETL_STATUS=NO_UPDATE"); PythonExit = 0; Status = "NO_UPDATE"; Exit = 0 }
    @{ Name = "NEW_QUARTER"; Lines = @("ETL_STATUS=NEW_QUARTER"); PythonExit = 0; Status = "NEW_QUARTER"; Exit = 0 }
    @{ Name = "STAGING_READY"; Lines = @("ETL_STATUS=STAGING_READY"); PythonExit = 0; Status = "STAGING_READY"; Exit = 0 }
    @{ Name = "ALREADY_PREPARED"; Lines = @("ETL_STATUS=ALREADY_PREPARED"); PythonExit = 0; Status = "ALREADY_PREPARED"; Exit = 0 }
    @{ Name = "ETL_ERROR"; Lines = @("ETL_STATUS=ETL_ERROR"); PythonExit = 1; Status = "ETL_ERROR"; Exit = 1 }
    @{ Name = "MISSING_STATUS"; Lines = @("No status"); PythonExit = 0; Status = "ETL_ERROR"; Exit = 1 }
    @{ Name = "UNKNOWN_STATUS"; Lines = @("ETL_STATUS=UNKNOWN"); PythonExit = 0; Status = "ETL_ERROR"; Exit = 1 }
    @{ Name = "DUPLICATE_STATUS"; Lines = @("ETL_STATUS=NO_UPDATE", "ETL_STATUS=NO_UPDATE"); PythonExit = 0; Status = "ETL_ERROR"; Exit = 1 }
    @{ Name = "NONZERO_EXIT"; Lines = @("ETL_STATUS=NEW_QUARTER"); PythonExit = 1; Status = "ETL_ERROR"; Exit = 1 }
)

try {
    New-Item -ItemType Directory -Path $quarterly -Force | Out-Null
    $wrapper = Join-Path $quarterly "run_quarterly_local.ps1"
    Copy-Item -LiteralPath $source -Destination $wrapper
    $mock = Join-Path $quarterly "run_quarterly.py"
    $logDir = Join-Path $root "ba_quarterly_test/logs"

    foreach ($case in $cases) {
        if (Test-Path -LiteralPath $logDir) {
            Remove-Item -LiteralPath $logDir -Recurse -Force
        }

        $code = @($case.Lines | ForEach-Object { "print('$_', flush=True)" })
        $code += "raise SystemExit($($case.PythonExit))"
        Set-Content -LiteralPath $mock -Value $code -Encoding ASCII

        $output = @(& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $wrapper -SkipNotifications)
        $actualExit = $LASTEXITCODE
        $logs = @(Get-ChildItem -LiteralPath $logDir -Filter "*.log" -File)
        if ($logs.Count -ne 1) {
            throw "$($case.Name): expected exactly one log"
        }
        $statusLines = @(Get-Content -LiteralPath $logs[0].FullName |
            Where-Object { $_ -match '^MONITOR_STATUS=' })
        $expected = "MONITOR_STATUS=$($case.Status)"

        if ($actualExit -ne $case.Exit -or
            $statusLines.Count -ne 1 -or
            $statusLines[0] -cne $expected -or
            @($output | Where-Object { $_ -ceq $expected }).Count -ne 1) {
            throw "$($case.Name): FAIL; exit=$actualExit; status=$($statusLines -join ', '); output=$($output -join ' | ')"
        }
        $expectedNotification = if ($case.Status -in @("NO_UPDATE", "ALREADY_PREPARED")) {
            "NOTIFICATION_STATUS=NOT_REQUIRED"
        }
        else {
            "NOTIFICATION_STATUS=SKIPPED"
        }
        $notificationLines = @(Get-Content -LiteralPath $logs[0].FullName |
            Where-Object { $_ -match '^NOTIFICATION_STATUS=' })
        if ($notificationLines.Count -ne 1 -or
            $notificationLines[0] -cne $expectedNotification -or
            @($output | Where-Object { $_ -ceq $expectedNotification }).Count -ne 1) {
            throw "$($case.Name): unexpected notification status: $($notificationLines -join ', ')"
        }
        Write-Host "$($case.Name): PASS ($expected, exit=$actualExit)"
    }
    Write-Host "ALL $($cases.Count) TESTS PASSED"
}
finally {
    if (Test-Path -LiteralPath $root) {
        Remove-Item -LiteralPath $root -Recurse -Force
    }
}
