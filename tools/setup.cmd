@echo off
rem DotaImprove setup: downloads the verified ZIP into the user folder and makes shortcuts.
setlocal
set "DOTAIMPROVE_SETUP=%~f0"
rem A PowerShell 7 or Codex terminal leaves its modules in PSModulePath and hides Get-FileHash.
set "PSModulePath="
rem Full path: cmd looks in the current folder (usually Downloads) first, so a planted powershell.bat there would run.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "$s=[IO.File]::ReadAllText($env:DOTAIMPROVE_SETUP,[Text.Encoding]::UTF8); iex $s.Substring($s.LastIndexOf('#PS#')+4)"
set "CODE=%errorlevel%"
if not "%CODE%"=="0" pause
exit /b %CODE%
#PS#
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$url = '@ZIP_URL@'
$sha = '@SHA256@'
$version = '@VERSION@'
# DOTAIMPROVE_TEST — проверка сборки: ставит в эту папку, ярлыки кладёт туда же, приложение не запускает.
$test = $env:DOTAIMPROVE_TEST
$base = if ($test) { $test } else { $env:LOCALAPPDATA }
$dir = Join-Path $base 'DotaImprove'
$new = $dir + '.new'
$python = Join-Path $dir 'runtime\pythonw.exe'
$launcher = '"' + (Join-Path $dir 'launcher.pyw') + '"'
$issues = 'https://github.com/Alexeyhehey/dota-tracker/issues/new'
# Язык сообщений: как у клиента — русский для ru/uk/be/kk, иначе английский. DOTAIMPROVE_LANG — для проверок.
$lang = $env:DOTAIMPROVE_LANG
if ($lang -notin 'ru', 'en') {
    $lang = if ((Get-UICulture).TwoLetterISOLanguageName -in 'ru', 'uk', 'be', 'kk') { 'ru' } else { 'en' }
}
$T = @{
    ru = @{
        have = 'DotaImprove {0} уже установлен. Обновляю ярлыки и запускаю.'
        fix = 'Установка повреждена (нет файла {0}). Ставлю DotaImprove {1} заново, настройки и вход сохранятся.'
        old = 'Установлена версия {0}. Ставлю DotaImprove {1}, настройки и вход сохранятся.'
        unknown = 'Не удалось узнать установленную версию. Ставлю DotaImprove {0}, настройки и вход сохранятся.'
        get = 'Скачиваю DotaImprove {0}, около 15 МБ...'
        unpack = 'Распаковываю...'
        done = 'Готово. Ярлык DotaImprove лежит на рабочем столе и в меню «Пуск».'
        next = 'В окне приложения нажмите «Войти через Steam», затем «Настроить Dota».'
        fail = 'Не получилось установить DotaImprove.'
        net = 'Нет связи с GitHub: установщик не смог скачать файл. Проверьте интернет (VPN, прокси, антивирус) и запустите этот файл снова.'
        hash = 'Файл скачался повреждённым: контрольная сумма не совпала, ставить его небезопасно. Запустите этот файл снова; если повторится — скачайте установщик заново с сайта.'
        space = 'Не хватает места на диске: нужно около {0} МБ свободных. Освободите место и запустите этот файл снова.'
        access = 'Нет доступа к папке {0}: файлы заняты или нет прав на запись. Закройте DotaImprove, подождите минуту и запустите этот файл снова.'
        running = 'DotaImprove сейчас запущен. Закройте окно приложения, подождите несколько секунд и запустите этот файл снова.'
        other = 'Что-то пошло не так. Запустите этот файл снова.'
        help = 'Не помогло — напишите нам: {0} (приложите текст ниже).'
        raw = 'Подробности: {0}'
    }
    en = @{
        have = 'DotaImprove {0} is already installed. Updating shortcuts and starting it.'
        fix = 'The installation is damaged ({0} is missing). Reinstalling DotaImprove {1}; your settings and sign-in are kept.'
        old = 'Version {0} is installed. Installing DotaImprove {1}; your settings and sign-in are kept.'
        unknown = 'Could not tell which version is installed. Installing DotaImprove {0}; your settings and sign-in are kept.'
        get = 'Downloading DotaImprove {0}, about 15 MB...'
        unpack = 'Unpacking...'
        done = 'Done. The DotaImprove shortcut is on the desktop and in the Start menu.'
        next = 'In the app window click "Sign in with Steam", then "Set up Dota".'
        fail = 'Could not install DotaImprove.'
        net = 'No connection to GitHub: the installer could not download the file. Check your internet (VPN, proxy, antivirus) and run this file again.'
        hash = 'The download is damaged: the checksum does not match, so it is not safe to install. Run this file again; if it repeats, download the installer again from the website.'
        space = 'Not enough disk space: about {0} MB free is needed. Free some space and run this file again.'
        access = 'Cannot write to {0}: files are in use or access is denied. Close DotaImprove, wait a minute and run this file again.'
        running = 'DotaImprove is running. Close the app window, wait a few seconds and run this file again.'
        other = 'Something went wrong. Run this file again.'
        help = 'Still not working? Tell us: {0} (include the text below).'
        raw = 'Details: {0}'
    }
}[$lang]
function Say($key) { Write-Host ($T[$key] -f $args) }

function VersionKey($text) {
    # «0.1.13» -> «000…000.000…001.000…013»: строки сравниваются как версии; не версия -> $null.
    # Части дополняются нулями строкой, без [int]: число больше int32 не роняет установщик.
    if ("$text" -notmatch '^\d+(\.\d+)*$') { return $null }
    # Длинная часть — до цикла: return внутри «$parts = foreach» не отменяет уже выведенные части.
    if (("$text" -split '\.') | Where-Object { $_.TrimStart('0').Length -gt 20 }) { return $null }
    $parts = foreach ($part in ("$text" -split '\.')) { $part.TrimStart('0').PadLeft(20, '0') }
    $parts -join '.'
}

function Read-State($from) {
    $path = Join-Path $from 'state.json'
    try { return [IO.File]::ReadAllText($path) | ConvertFrom-Json } catch { return $null }
}

function Installed-Version($state) {
    if ($state -and (VersionKey $state.current)) { return $state.current }
    # state.json испорчен: лаунчер возьмёт самую новую папку versions — так же решаем и здесь.
    $found = @(Get-ChildItem (Join-Path $dir 'versions') -Directory -ErrorAction SilentlyContinue |
        Where-Object { VersionKey $_.Name } | Sort-Object { VersionKey $_.Name })
    if ($found.Count) { return $found[-1].Name }
    return $null
}

function Missing-File($have) {
    # Первый отсутствующий ключевой файл установки или $null, если всё на месте.
    $need = 'launcher.pyw', 'client.json', 'runtime\pythonw.exe', 'runtime\python.exe'
    if ($have) { $need += "versions\$have\tracker\overlay.py" } else { $need += 'versions' }
    foreach ($name in $need) { if (-not (Test-Path (Join-Path $dir $name))) { return $name } }
    return $null
}

function App-Running {
    # Мьютекс держит лаунчер, пока приложение открыто (tracker/launcher.py, MUTEX_NAME). В проверке сборки —
    # своё имя: настоящий клиент на том же ПК не должен влиять на тесты.
    $name = if ($test) { $env:DOTAIMPROVE_TEST_MUTEX } else { 'Local\DotaTrackerLauncher' }
    if (-not $name) { return $false }
    try { ([Threading.Mutex]::OpenExisting($name)).Dispose(); return $true } catch { return $false }
}

function Free-MB($path) {
    try { return [math]::Floor((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($path))).AvailableFreeSpace / 1MB) }
    catch { return [double]::MaxValue }
}

function Save-State($old) {
    # Новая папка получает состояние прежней: install_id (доля раскатки) и max_seq (защита от отката манифеста).
    # Версия — вшитая, из прежнего списка плохих её убираем: эту сборку ставим заново.
    if (-not $old) { return }
    $state = [ordered]@{
        current = $version; previous = $null; pending = $null
        bad = @(@($old.bad) | Where-Object { $_ -and $_ -ne $version })
        max_seq = if ($old.max_seq) { [long]$old.max_seq } else { 0 }
        install_id = if ($old.install_id) { [string]$old.install_id } else { [guid]::NewGuid().ToString('N') }
    }
    $json = ConvertTo-Json -InputObject $state -Depth 3
    [IO.File]::WriteAllText((Join-Path $new 'state.json'), $json, (New-Object Text.UTF8Encoding $false))
}

$why = $null    # причина для игрока, если она известна заранее
$stage = ''
$needMB = 200
try {
    $state = $null
    $reason = $null
    $src = $null    # откуда берём profile и state.json прежней установки
    if (Test-Path $dir) {
        $src = $dir
    } else {
        # Прошлая установка оборвалась между переименованиями: DotaImprove уже в .old-*, а .new ещё не на месте.
        # Данные игрока — в самой новой копии с лаунчером; без них игрок потерял бы вход, токен GSI и настройки.
        $src = Get-ChildItem $base -Directory -Filter 'DotaImprove.old-*' -ErrorAction SilentlyContinue |
            Where-Object { Test-Path (Join-Path $_.FullName 'launcher.pyw') } |
            Sort-Object Name | Select-Object -Last 1 | ForEach-Object { $_.FullName }
        if ($src) { $reason = 'fix'; $missing = 'DotaImprove' }
    }
    if ($src) { $state = Read-State $src }
    if (Test-Path $dir) {
        $have = Installed-Version $state
        $missing = Missing-File $have
        if (-not (Test-Path (Join-Path $dir 'launcher.pyw'))) {
            $reason = $null    # папка без лаунчера — след прерванной установки: ставим как впервые
        } elseif ($missing) {
            $reason = 'fix'
        } elseif (-not $have) {
            $reason = 'unknown'    # лаунчер есть, а версии не найти: ставим заново
        } elseif ((VersionKey $have) -lt (VersionKey $version)) {
            $reason = 'old'
        } else {
            $reason = 'have'    # та же или новее (обновилась сама): не откатываем
        }
    }
    if ($reason -eq 'have') {
        Say have $have
    } else {
        if ($reason -eq 'fix') { Say fix $missing $version }
        elseif ($reason -eq 'old') { Say old $have $version }
        elseif ($reason -eq 'unknown') { Say unknown $version }
        if ($reason -and (App-Running)) { $why = 'running'; throw 'app is running' }
        if ($test -and $env:DOTAIMPROVE_TEST_NEED_MB) { $needMB = [double]$env:DOTAIMPROVE_TEST_NEED_MB }
        if ((Free-MB $base) -lt $needMB -or (Free-MB $env:TEMP) -lt $needMB) { $why = 'space'; throw "free < $needMB MB" }
        Say get $version
        $zip = Join-Path $env:TEMP ('dotaimprove-' + [guid]::NewGuid().ToString('N') + '.zip')
        $stage = 'download'
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
        $stage = ''
        if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha) {
            Remove-Item $zip -Force
            $why = 'hash'
            throw 'SHA-256 mismatch'
        }
        Say unpack
        if (Test-Path $new) { Remove-Item $new -Recurse -Force }
        New-Item -ItemType Directory $new | Out-Null
        $tar = Join-Path $env:SystemRoot 'System32\tar.exe'  # есть с Windows 10 1803 и в 14 раз быстрее
        if (Test-Path $tar) {
            & $tar -xf $zip -C $new
            if ($LASTEXITCODE) { throw "tar exit code $LASTEXITCODE" }
        } else {
            Expand-Archive -LiteralPath $zip -DestinationPath $new -Force
        }
        Remove-Item $zip -Force
        # Данные игрока (вход, токен GSI, настройки, журналы) живут в profile: копируем, а не переносим —
        # оборвётся установка, прежняя папка останется целой. Копия старой папки — в DotaImprove.old-<время>.
        $carried = $false
        if ($src) {
            $oldProfile = Join-Path $src 'profile'
            if (Test-Path $oldProfile) { Copy-Item $oldProfile (Join-Path $new 'profile') -Recurse -Force; $carried = $true }
        }
        Save-State $state
        $stamp = 'DotaImprove.old-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
        $moved = $false
        # Антивирус проверяет свежие файлы и на секунды запрещает переименование: ждём до 30 с.
        if (Test-Path $dir) {
            for ($n = 1; ; $n++) {
                try { Rename-Item $dir $stamp; $moved = $true; break }
                catch { if ($n -ge 60) { throw }; Start-Sleep -Milliseconds 500 }
            }
        }
        try {
            for ($n = 1; ; $n++) {
                try { Rename-Item $new 'DotaImprove'; break }
                catch { if ($n -ge 60) { throw }; Start-Sleep -Milliseconds 500 }
            }
        } catch {
            # Новая папка не встала на место — возвращаем прежнюю, чтобы клиент запускался как раньше.
            # Не вышло и это — следующий запуск найдёт данные игрока в .old-* (см. начало).
            if ($moved) {
                for ($n = 1; $n -le 20; $n++) {
                    try { Rename-Item (Join-Path $base $stamp) 'DotaImprove'; break } catch { Start-Sleep -Milliseconds 500 }
                }
            }
            throw
        }
        # Старые копии копятся с каждой переустановкой: оставляем только последнюю. Копию с profile удаляем,
        # только если данные игрока перенесены в новую установку: иначе это единственное место, где они есть.
        Get-ChildItem $base -Directory -Filter 'DotaImprove.old-*' -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -ne $stamp -and ($carried -or -not (Test-Path (Join-Path $_.FullName 'profile'))) } |
            ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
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
    # Уже запущенный лаунчер новый запуск не дублирует, а поднимает его окно.
    if (-not $test) { Start-Process $python $launcher -WorkingDirectory $dir }
    Say done
    Say next
} catch {
    $e = $_.Exception
    $hr = @(for ($x = $e; $x; $x = $x.InnerException) { $x.HResult })
    $denied = $false
    for ($x = $e; $x; $x = $x.InnerException) { if ($x -is [UnauthorizedAccessException]) { $denied = $true } }
    $kind = if ($why) { $why }
        elseif ($hr -contains -2147024784 -or $hr -contains -2147024857) { 'space' }    # ERROR_DISK_FULL, ERROR_HANDLE_DISK_FULL
        elseif ($denied -or $hr -contains -2147024891 -or $hr -contains -2147024864 -or $hr -contains -2147024863) {
            'access'    # ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION
        }
        elseif ($stage -eq 'download') { 'net' }
        else { 'other' }
    Write-Host ''
    Write-Host $T.fail -ForegroundColor Red
    $text = switch ($kind) { 'space' { $T.space -f $needMB } 'access' { $T.access -f $dir } default { $T[$kind] } }
    Write-Host $text -ForegroundColor Red
    Write-Host ($T.help -f $issues)
    Write-Host ($T.raw -f $_.Exception.Message) -ForegroundColor DarkGray
    exit 1
}
