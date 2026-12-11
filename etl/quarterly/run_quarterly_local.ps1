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
    }
}

"MONITOR_STATUS=$status" | Tee-Object -FilePath $log -Append

if ($status -eq "ETL_ERROR" -and $exitCode -eq 0) {
    $exitCode = 1
}

exit $exitCode
