# Runs the MQTT tests on the board: pnet init -> pnet connect -> MQTT tests (see conftest.py).
# Usage:  .\run_mqtt_tests.ps1                      # both MQTT files
#         .\run_mqtt_tests.ps1 tests\test_07_mqtt.py -k round_trip
#         .\run_mqtt_tests.ps1 --run-long           # include the long idle/keepalive tests
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$Port = 'COM25',
    [string]$DeviceId = '1051899880',
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PytestArgs
)

$workspace = 'C:\Users\nandhana.c\zephyr_workspace'
$env:ZEPHYR_BASE = "$workspace\zephyr"
$env:PYTHONPATH = "$env:ZEPHYR_BASE\scripts\pylib\pytest-twister-harness\src;$env:ZEPHYR_BASE\scripts\pylib\twister"
$env:PATH = "$workspace\.venv\Scripts;$env:USERPROFILE\.nrfutil\bin;$env:PATH"

# Values come from testbed.local.yaml; stale PNET_* variables from earlier sessions would override them.
$stale = Get-ChildItem Env:PNET_* | Where-Object { $_.Name -ne 'PNET_PSK' }
foreach ($v in $stale) {
    Write-Host "Ignoring leftover override $($v.Name)=$($v.Value)" -ForegroundColor Yellow
    Remove-Item "Env:$($v.Name)"
}
if (-not $env:PNET_PSK) { $env:PNET_PSK = '12345678' }

Set-Location $PSScriptRoot
if (-not ($PytestArgs | Where-Object { $_ -like 'tests*' })) {
    $PytestArgs = @('tests/test_07_mqtt.py', 'tests/test_11_mqtt_extended.py') + $PytestArgs
}

python -m pytest --twister-harness --device-type=hardware "--device-serial=$Port" --runner=nrfutil "--device-id=$DeviceId" `
    --platform=nrf54lm20dk/nrf54lm20a/cpuapp "--build-dir=$workspace\zephyr_wifi_examples\build" `
    --testbed=testbed.local.yaml -rA -o log_cli_level=INFO @PytestArgs
