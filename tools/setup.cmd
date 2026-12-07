@echo off
rem DotaImprove setup: downloads the verified ZIP into the user folder and makes shortcuts.
setlocal
set "DOTAIMPROVE_SETUP=%~f0"
rem A PowerShell 7 or Codex terminal leaves its modules in PSModulePath and hides Get-FileHash.
set "PSModulePath="
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=[IO.File]::ReadAllText($env:DOTAIMPROVE_SETUP,[Text.Encoding]::UTF8); iex $s.Substring($s.LastIndexOf('#PS#')+4)"
set "CODE=%errorlevel%"
if not "%CODE%"=="0" pause
exit /b %CODE%
#PS#
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$url = '@ZIP_URL@'
$sha = '@SHA256@'
# DOTAIMPROVE_TEST — проверка сборки: ставит в эту папку, ярлыки кладёт туда же, приложение не запускает.
$test = $env:DOTAIMPROVE_TEST
$base = if ($test) { $test } else { $env:LOCALAPPDATA }
$dir = Join-Path $base 'DotaImprove'
$python = Join-Path $dir 'runtime\pythonw.exe'
$launcher = '"' + (Join-Path $dir 'launcher.pyw') + '"'
try {
    if (Test-Path (Join-Path $dir 'launcher.pyw')) {
        Write-Host 'DotaImprove уже установлен. Обновляю ярлыки и запускаю.'
    } else {
        Write-Host 'Скачиваю DotaImprove @VERSION@, около 15 МБ...'
        $zip = Join-Path $env:TEMP ('dotaimprove-' + [guid]::NewGuid().ToString('N') + '.zip')
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
        if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha) {
            Remove-Item $zip -Force
            throw 'файл скачался с ошибкой: контрольная сумма не совпала. Запустите установку ещё раз.'
        }
        Write-Host 'Распаковываю...'
        $new = $dir + '.new'
        if (Test-Path $new) { Remove-Item $new -Recurse -Force }
        New-Item -ItemType Directory $new | Out-Null
        $tar = Join-Path $env:SystemRoot 'System32\tar.exe'  # есть с Windows 10 1803 и в 14 раз быстрее
        if (Test-Path $tar) {
            & $tar -xf $zip -C $new
            if ($LASTEXITCODE) { throw 'не удалось распаковать архив.' }
        } else {
            Expand-Archive -LiteralPath $zip -DestinationPath $new -Force
        }
        Remove-Item $zip -Force
        # Папка без лаунчера — след прерванной установки: откладываем её, ничего не удаляя.
        if (Test-Path $dir) { Rename-Item $dir ('DotaImprove.old-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
        # Антивирус проверяет свежие файлы и на секунды запрещает переименование: ждём до 30 с.
        for ($n = 1; ; $n++) {
            try { Rename-Item $new 'DotaImprove'; break }
            catch { if ($n -ge 60) { throw }; Start-Sleep -Milliseconds 500 }
        }
    }
    $places = if ($test) { @($test) } else { 'Desktop', 'Programs' | ForEach-Object { [Environment]::GetFolderPath($_) } }
    $shell = New-Object -ComObject WScript.Shell
    foreach ($place in $places) {
        $link = $shell.CreateShortcut((Join-Path $place 'DotaImprove.lnk'))
        $link.TargetPath = $python
        $link.Arguments = $launcher
        $link.WorkingDirectory = $dir
        $link.Description = 'DotaImprove'
        $link.Save()
    }
    if (-not $test) { Start-Process $python $launcher -WorkingDirectory $dir }
    Write-Host 'Готово. Ярлык DotaImprove лежит на рабочем столе и в меню «Пуск».'
    Write-Host 'В окне приложения нажмите «Войти через Steam», затем «Настроить Dota».'
} catch {
    Write-Host ('Не получилось: ' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
