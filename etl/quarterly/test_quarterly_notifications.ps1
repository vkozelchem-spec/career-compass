$ErrorActionPreference = "Stop"

$source = Join-Path $PSScriptRoot "run_quarterly_local.ps1"
$root = Join-Path ([System.IO.Path]::GetTempPath()) ("career_compass_notifications_" + [guid]::NewGuid().ToString("N"))
$cases = @(
    @{ Name = "NEW_QUARTER_SENT"; Status = "NEW_QUARTER"; Exit = 0; Notification = "SENT" }
    @{ Name = "ETL_ERROR_SENT"; Status = "ETL_ERROR"; Exit = 1; Notification = "SENT" }
    @{ Name = "NEW_QUARTER_FAILED"; Status = "NEW_QUARTER"; Exit = 0; Notification = "FAILED" }
    @{ Name = "ETL_ERROR_FAILED"; Status = "ETL_ERROR"; Exit = 1; Notification = "FAILED" }
    @{ Name = "STAGING_READY_SENT"; Status = "STAGING_READY"; Exit = 0; Notification = "SENT" }
    @{ Name = "STAGING_READY_FAILED"; Status = "STAGING_READY"; Exit = 0; Notification = "FAILED" }
    @{ Name = "ALREADY_PREPARED"; Status = "ALREADY_PREPARED"; Exit = 0; Notification = "NOT_REQUIRED" }
    @{ Name = "NO_UPDATE"; Status = "NO_UPDATE"; Exit = 0; Notification = "NOT_REQUIRED" }
)

try {
    foreach ($case in $cases) {
        $caseRoot = Join-Path $root $case.Name
        $quarterly = Join-Path $caseRoot "etl/quarterly"
        New-Item -ItemType Directory -Path $quarterly -Force | Out-Null
        $wrapper = Join-Path $quarterly "run_quarterly_local.ps1"
        Copy-Item -LiteralPath $source -Destination $wrapper
        if ($case.Notification -eq "FAILED") {
            $content = Get-Content -LiteralPath $wrapper -Raw
            $needle = "Import-Module BurntToast -ErrorAction Stop"
            if ([regex]::Matches($content, [regex]::Escape($needle)).Count -ne 1) {
                throw "Expected exactly one BurntToast import in wrapper"
            }
            $content = $content.Replace($needle, 'throw "Simulated BurntToast import failure"')
            Set-Content -LiteralPath $wrapper -Value $content -Encoding UTF8
        }
        $mock = Join-Path $quarterly "run_quarterly.py"
        Set-Content -LiteralPath $mock -Encoding ASCII -Value @(
            "print('ETL_STATUS=$($case.Status)', flush=True)"
            "raise SystemExit($($case.Exit))"
        )
        $output = @(& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $wrapper)
        $actualExit = $LASTEXITCODE
        $logDir = Join-Path $caseRoot "ba_quarterly_test/logs"
        $logs = @(Get-ChildItem -LiteralPath $logDir -Filter "*.log" -File)
        if ($logs.Count -ne 1) { throw "$($case.Name): expected exactly one log" }
        $lines = @(Get-Content -LiteralPath $logs[0].FullName)
        foreach ($prefix in @("MONITOR_STATUS", "NOTIFICATION_STATUS")) {
            $value = if ($prefix -eq "MONITOR_STATUS") { $case.Status } else { $case.Notification }
            $expected = "$prefix=$value"
            $matches = @($lines | Where-Object { $_ -match "^$prefix=" })
            if ($matches.Count -ne 1 -or $matches[0] -cne $expected -or
                @($output | Where-Object { $_ -ceq $expected }).Count -ne 1) {
                throw "$($case.Name): expected $expected; output=$($output -join ' | ')"
            }
        }
        if ($actualExit -ne $case.Exit) { throw "$($case.Name): unexpected exit=$actualExit" }
        $errors = @($lines | Where-Object { $_ -match '^Notification error:' })
        if ($case.Notification -eq "FAILED") {
            if ($errors.Count -ne 1 -or $errors[0] -cne 'Notification error: Simulated BurntToast import failure') {
                throw "$($case.Name): expected simulated notification error in log"
            }
        } elseif ($errors.Count -ne 0) {
            throw "$($case.Name): unexpected notification error"
        }
        Write-Host "$($case.Name): PASS (MONITOR_STATUS=$($case.Status), NOTIFICATION_STATUS=$($case.Notification), exit=$actualExit)"
    }
    Write-Host "ALL $($cases.Count) NOTIFICATION TESTS PASSED"
}
finally {
    if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
}
