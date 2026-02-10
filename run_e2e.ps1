# Запуск Appium и E2E теста с корректными путями.
# Требуется: Node.js (appium), Python (pytest), ADB (через Android SDK).
# Устройство: adb connect <SELECTEL_DEVICE_UDID> перед запуском.

$ErrorActionPreference = "Stop"
$ProjectRoot = $PSScriptRoot
if (-not $ProjectRoot) { $ProjectRoot = Get-Location }

# ANDROID_HOME нужен процессу Appium (UiAutomator2)
$DefaultAndroidSdk = Join-Path $env:LOCALAPPDATA "Android\Sdk"
if (-not $env:ANDROID_HOME) {
    if (Test-Path $DefaultAndroidSdk) {
        $env:ANDROID_HOME = $DefaultAndroidSdk
        $env:ANDROID_SDK_ROOT = $DefaultAndroidSdk
        Write-Host "[run_e2e] ANDROID_HOME = $env:ANDROID_HOME"
    } else {
        Write-Host "[run_e2e] ANDROID_HOME не задан и не найден по умолчанию: $DefaultAndroidSdk"
        Write-Host "Задайте в .env или в системе: ANDROID_HOME=<путь к Android SDK>"
        exit 1
    }
} else {
    if (-not $env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT = $env:ANDROID_HOME }
}

# Опционально: подгрузить ANDROID_HOME из .env
$EnvFile = Join-Path $ProjectRoot ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile -Encoding UTF8 | ForEach-Object {
        if ($_ -match '^\s*ANDROID_HOME\s*=\s*(.+)$') {
            $v = $matches[1].Trim()
            if ($v -and $v -notmatch '^\$') {
                $env:ANDROID_HOME = $v
                $env:ANDROID_SDK_ROOT = $v
            }
        }
        if ($_ -match '^\s*ANDROID_SDK_ROOT\s*=\s*(.+)$') {
            $v = $matches[1].Trim()
            if ($v -and $v -notmatch '^\$') { $env:ANDROID_SDK_ROOT = $v }
        }
    }
}

# Запуск Appium в отдельном процессе (чтобы имел ANDROID_HOME)
Write-Host "[run_e2e] Запуск Appium..."
$appiumJob = Start-Process -FilePath "appium" -WorkingDirectory $ProjectRoot -PassThru -WindowStyle Normal
try {
    Start-Sleep -Seconds 8
    Push-Location $ProjectRoot
    Write-Host "[run_e2e] Запуск pytest..."
    & python -m pytest test_e2e_selectel_mlbb.py -v -m e2e
    $pytestExit = $LASTEXITCODE
} finally {
    Pop-Location
    if ($appiumJob -and -not $appiumJob.HasExited) {
        Stop-Process -Id $appiumJob.Id -Force -ErrorAction SilentlyContinue
    }
}
exit $pytestExit
