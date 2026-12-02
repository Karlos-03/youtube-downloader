param (
    [Parameter(Mandatory = $true)]
    [ValidateSet('instalar', 'iniciar', 'detener')]
    [string]$Accion
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$tools = Join-Path $root '.tools'
$local = Join-Path $root '.local'
$processFile = Join-Path $local 'servicios.json'
$bootstrap = Join-Path $local 'instalacion'
$venv = Join-Path $backend '.venv'
$venvPython = Join-Path $venv 'Scripts\python.exe'
$bundledPython = Join-Path $tools 'python-3.14.10\tools\python.exe'
$bundledFfmpeg = Join-Path $tools 'ffmpeg-9.1-essentials_build\bin'
$site = 'http://127.0.0.1:5173/'

function Invoke-Checked($program, [string[]]$arguments, [string]$message) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "$message (codigo $LASTEXITCODE)." }
}

function Test-PermanentPath([string]$path) {
    if (-not $path -or -not (Test-Path -LiteralPath $path)) { return $false }
    $absolute = (Resolve-Path -LiteralPath $path).ProviderPath
    $temp = [IO.Path]::GetTempPath().TrimEnd('\')
    return $absolute -ine $temp -and
        -not $absolute.StartsWith($temp + '\', [StringComparison]::OrdinalIgnoreCase)
}

function Find-Tool([string]$name) {
    Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notmatch '\\WindowsApps\\' -and (Test-PermanentPath $_.Source) } |
        Select-Object -First 1 -ExpandProperty Source
}

function Get-PythonConfig([string]$program, [string[]]$prefix = @()) {
    if (-not (Test-PermanentPath $program)) { return }
    try {
        $result = & $program @prefix -I -c 'import sys; print(sys.executable); print(sys.prefix); print(sys.base_prefix); print(sys.version.split()[0])' 2>$null
        if ($LASTEXITCODE -eq 0 -and $result.Count -eq 4 -and $result[3] -match '^3\.14\.\d+$' -and
            (Test-PermanentPath $result[0]) -and (Test-PermanentPath $result[2])) {
            return [pscustomobject]@{ Executable = $result[0]; Prefix = $result[1]; Base = $result[2]; Version = $result[3] }
        }
    } catch {
        # An unavailable launcher or invalid virtual environment is not a candidate.
        return
    }
}

function Find-BasePython {
    $config = Get-PythonConfig $bundledPython
    if ($config) { return $config }
    $launcher = Find-Tool 'py.exe'
    if ($launcher) {
        $config = Get-PythonConfig $launcher @('-3.14')
        if ($config -and $config.Prefix -eq $config.Base) { return $config }
    }
    foreach ($candidate in @((Find-Tool 'python.exe'), (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe'))) {
        $config = Get-PythonConfig $candidate
        if ($config -and $config.Prefix -eq $config.Base) { return $config }
    }
}

function Get-Node {
    $node = Find-Tool 'node.exe'
    if (-not $node) { throw 'Instala Node.js para Windows y abre una terminal nueva antes de continuar.' }
    $version = & $node --version
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^v(\d+)\.(\d+)\.\d+$' -or
        -not (([int]$Matches[1] -eq 22 -and [int]$Matches[2] -ge 12) -or ([int]$Matches[1] -ge 24))) {
        throw "Node.js incompatible ($version). Usa Node.js 22.12+ de la rama 22 o Node.js 24 o posterior."
    }
    Write-Host "Node.js $version"
    return $node
}

function Test-Ffmpeg([string]$directory) {
    if (-not $directory -or -not (Test-PermanentPath $directory)) { return $false }
    $ffmpeg = Join-Path $directory 'ffmpeg.exe'
    $ffprobe = Join-Path $directory 'ffprobe.exe'
    if (-not (Test-Path -LiteralPath $ffmpeg -PathType Leaf) -or
        -not (Test-Path -LiteralPath $ffprobe -PathType Leaf)) { return $false }
    try {
        $encoders = & $ffmpeg -hide_banner -encoders 2>$null | Out-String
        if ($LASTEXITCODE -ne 0) { return $false }
        & $ffprobe -version 2>$null | Out-Null
        return $LASTEXITCODE -eq 0 -and $encoders -match '(?m)^\s*A\S+\s+libmp3lame\s' -and
            $encoders -match '(?m)^\s*A\S+\s+aac\s' -and $encoders -match '(?m)^\s*V\S+\s+libx264\s'
    } catch { return $false }
}

function Find-Ffmpeg {
    if (Test-Ffmpeg $bundledFfmpeg) { return $bundledFfmpeg }
    $ffmpeg = Find-Tool 'ffmpeg.exe'
    if ($ffmpeg) {
        $directory = Split-Path -Parent $ffmpeg
        if (Test-Ffmpeg $directory) { return $directory }
    }
}

function Get-VerifiedArchive([string]$name, [string]$url, [string]$sha256) {
    New-Item -ItemType Directory -Path $bootstrap -Force | Out-Null
    $file = Join-Path $bootstrap $name
    if (-not (Test-Path -LiteralPath $file)) {
        Write-Host "Descargando $name..."
        $partial = "$file.part"
        try {
            Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 300 -OutFile $partial
            if ((Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash -ine $sha256) {
                throw "La descarga de $name no coincide con su SHA-256."
            }
            Move-Item -LiteralPath $partial -Destination $file
        } finally {
            if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force }
        }
    }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ine $sha256) {
        throw "El archivo $file no coincide con su SHA-256. Retiralo y vuelve a ejecutar instalar.bat."
    }
    return $file
}

function Install-BasePython {
    $target = Split-Path -Parent (Split-Path -Parent $bundledPython)
    $archive = Get-VerifiedArchive 'python-3.14.10-win-x64.nupkg' 'https://api.nuget.org/v3-flatcontainer/python/3.14.10/python.3.14.10.nupkg' 'F54BA67C9951C3D773EA47D2BB095150C037C399F0423A968BCDA22809241784'
    New-Item -ItemType Directory -Path $target -Force | Out-Null
    Invoke-Checked 'tar.exe' @('-xf', $archive, '-C', $target, 'tools') 'No se pudo extraer Python'
    $config = Get-PythonConfig $bundledPython
    if (-not $config) { throw 'Python no funciona en la ubicacion permanente.' }
    Remove-Item -LiteralPath $archive
    return $config
}

function Install-Ffmpeg {
    $archive = Get-VerifiedArchive 'ffmpeg-9.1-essentials_build.zip' 'https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip' 'B9BBBB3ACECE000CBEEC994F856649354E52C773807841E78908374B24D658FD'
    New-Item -ItemType Directory -Path $tools -Force | Out-Null
    Invoke-Checked 'tar.exe' @(
        '-xf', $archive, '-C', $tools, 'ffmpeg-9.1-essentials_build/bin/ffmpeg.exe',
        'ffmpeg-9.1-essentials_build/bin/ffprobe.exe', 'ffmpeg-9.1-essentials_build/LICENSE'
    ) 'No se pudo extraer FFmpeg'
    if (-not (Test-Ffmpeg $bundledFfmpeg)) { throw 'FFmpeg o FFprobe no funcionan en la ubicacion permanente.' }
    Remove-Item -LiteralPath $archive
    return $bundledFfmpeg
}

function Get-RecordedProcess($record) {
    $process = Get-Process -Id $record.Id -ErrorAction SilentlyContinue
    if ($process -and $process.Path -eq $record.Executable -and
        $process.StartTime.ToFileTimeUtc().ToString() -eq $record.Started) { return $process }
}

function Get-RunningServices {
    if (-not (Test-Path -LiteralPath $processFile)) { return }
    $records = Get-Content -Raw -LiteralPath $processFile | ConvertFrom-Json
    foreach ($record in @($records)) {
        if ($record.Service -in @('backend', 'frontend') -and (Get-RecordedProcess $record)) { $record }
    }
}

function Save-Services([object[]]$records) {
    New-Item -ItemType Directory -Path $local -Force | Out-Null
    $pending = "$processFile.tmp"
    [IO.File]::WriteAllText($pending, (ConvertTo-Json -InputObject @($records)))
    Move-Item -LiteralPath $pending -Destination $processFile -Force
}

function Stop-ServiceProcess($record) {
    $process = Get-RecordedProcess $record
    if (-not $process) { return }
    & taskkill.exe /PID $record.Id /T /F | Out-Null
    if (-not $process.WaitForExit(5000)) { throw "No se pudo detener $($record.Service), PID $($record.Id)." }
    Write-Host "$($record.Service) detenido."
}

function Test-FrontendInstallation($node, $npm) {
    $installedPath = Join-Path $frontend 'node_modules\.package-lock.json'
    if (-not (Test-Path -LiteralPath $installedPath) -or -not (Test-Path -LiteralPath (Join-Path $frontend 'node_modules\vite\bin\vite.js'))) {
        return $false
    }
    # npm uses an empty key for the root package, which Windows PowerShell cannot deserialize.
    $compareLocks = @'
const fs = require('node:fs');
const readPackages = path => JSON.parse(fs.readFileSync(path, 'utf8')).packages;
const installed = Object.entries(readPackages('node_modules/.package-lock.json'));
const locked = readPackages('package-lock.json');
if (!installed.every(([name, entry]) => locked[name]?.version === entry.version)) process.exitCode = 1;
'@
    & $node -e $compareLocks
    if ($LASTEXITCODE -ne 0) { return $false }
    & $npm ls --all --silent | Out-Null
    return $LASTEXITCODE -eq 0
}

function Install-Local {
    $node = Get-Node
    $npm = Find-Tool 'npm.cmd'
    if (-not $npm) { throw 'Falta npm.cmd. Comprueba la instalacion de Node.js.' }
    $running = @(Get-RunningServices)
    if ($running.Count) { throw 'Deten los servicios con detener.bat antes de instalar dependencias.' }

    $config = Get-PythonConfig $venvPython
    if (-not $config -or $config.Prefix -ne $venv) {
        $base = Find-BasePython
        if (-not $base) { $base = Install-BasePython }
        Write-Host "Creando backend\.venv con Python $($base.Version)..."
        Invoke-Checked $base.Executable @('-m', 'venv', $venv) 'No se pudo crear backend\.venv'
        $config = Get-PythonConfig $venvPython
        if (-not $config -or $config.Prefix -ne $venv) { throw 'El entorno virtual no quedo vinculado a un Python permanente.' }
    }
    Write-Host "Python $($config.Version): $($config.Executable)"
    Invoke-Checked $venvPython @('-m', 'pip', 'install', '--disable-pip-version-check', '-r', (Join-Path $backend 'requirements.txt')) 'No se pudieron instalar las dependencias de Python'
    Invoke-Checked $venvPython @('-m', 'pip', 'check') 'Las dependencias de Python son incompatibles'

    $mediaBin = Find-Ffmpeg
    if (-not $mediaBin) { $mediaBin = Install-Ffmpeg }
    Write-Host "FFmpeg y FFprobe: $mediaBin"

    Push-Location -LiteralPath $frontend
    try {
        if (Test-FrontendInstallation $node $npm) {
            Write-Host 'Dependencias de Vite: se reutiliza node_modules.'
        } else {
            Invoke-Checked $npm @('ci', '--no-audit', '--no-fund') 'No se pudieron instalar las dependencias de Vite'
        }
    } finally { Pop-Location }
    Write-Host 'Instalacion lista. Ejecuta iniciar.bat.'
}

function Test-Port([int]$port) {
    $socket = [Net.Sockets.TcpClient]::new()
    try {
        $socket.Connect('127.0.0.1', $port)
        return $true
    } catch [Net.Sockets.SocketException] { return $false }
    finally { $socket.Dispose() }
}

function Start-ServiceProcess($service, $executable, [string[]]$arguments, $workingDirectory, $logs) {
    $log = Join-Path $logs "$service.stderr.log"
    $settings = @{
        FilePath = $executable; ArgumentList = $arguments; WorkingDirectory = $workingDirectory
        WindowStyle = 'Hidden'; PassThru = $true; RedirectStandardError = $log
        RedirectStandardOutput = Join-Path $logs "$service.stdout.log"
    }
    $process = Start-Process @settings
    return [pscustomobject]@{
        Service = $service; Id = $process.Id; Executable = $executable
        Started = $process.StartTime.ToFileTimeUtc().ToString(); Log = $log
    }
}

function Wait-ForApplication([object[]]$records) {
    $end = [datetime]::UtcNow.AddSeconds(90)
    do {
        foreach ($record in $records) {
            if (-not (Get-RecordedProcess $record)) {
                throw "$($record.Service) se cerro durante el arranque. Revisa $($record.Log)"
            }
        }
        try {
            $api = Invoke-RestMethod -Uri ($site + 'api/health') -TimeoutSec 3
            $page = Invoke-WebRequest -Uri $site -UseBasicParsing -TimeoutSec 3
            if ($api.status -eq 'ok' -and $page.StatusCode -eq 200 -and $page.Content -match '<div id="app">') { return }
        } catch { $reason = $_.Exception.Message }
        Start-Sleep -Milliseconds 600
    } while ([datetime]::UtcNow -lt $end)
    throw "Vite y Flask no respondieron conjuntamente. $reason Revisa los registros de .local\logs."
}

function Start-Local {
    $running = @(Get-RunningServices)
    foreach ($service in @(@{ Name = 'backend'; Port = 5000 }, @{ Name = 'frontend'; Port = 5173 })) {
        if ($running.Service -notcontains $service.Name -and (Test-Port $service.Port)) {
            throw "El puerto $($service.Port) ya esta ocupado por un proceso ajeno a iniciar.bat."
        }
    }
    if ($running.Count -eq 2) {
        Wait-ForApplication $running
        Write-Host "Los servicios ya estan activos en $site"
        return
    }

    $config = Get-PythonConfig $venvPython
    $mediaBin = Find-Ffmpeg
    $node = Get-Node
    $vite = Join-Path $frontend 'node_modules\vite\bin\vite.js'
    if (-not $config -or $config.Prefix -ne $venv -or -not $mediaBin -or -not (Test-Path -LiteralPath $vite)) {
        throw 'Faltan dependencias permanentes. Ejecuta instalar.bat primero.'
    }
    $env:PATH = "$mediaBin;$env:PATH"
    $env:PYTHONUTF8 = '1'
    $env:PYTHONUNBUFFERED = '1'
    $env:HOST = '127.0.0.1'
    $env:PORT = '5000'
    $env:VITE_API_BASE_URL = '/api'
    Push-Location -LiteralPath $backend
    try {
        Invoke-Checked $venvPython @('-c', 'import flask, flask_cors, yt_dlp, yt_dlp_ejs') 'El backend esta incompleto. Ejecuta instalar.bat'
    } finally { Pop-Location }

    $logs = Join-Path $local ('logs\' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
    New-Item -ItemType Directory -Path $logs -Force | Out-Null
    $created = @()
    try {
        if ($running.Service -notcontains 'backend') {
            $created += Start-ServiceProcess 'backend' $venvPython @('app.py') $backend $logs
            Save-Services ($running + $created)
        }
        if ($running.Service -notcontains 'frontend') {
            $created += Start-ServiceProcess 'frontend' $node @('node_modules\vite\bin\vite.js', '--host', '127.0.0.1', '--port', '5173', '--strictPort') $frontend $logs
            Save-Services ($running + $created)
        }
        Wait-ForApplication ($running + $created)
    } catch {
        foreach ($record in $created) { Stop-ServiceProcess $record }
        Save-Services @(Get-RunningServices)
        throw
    }
    foreach ($record in $running + $created) { Write-Host "$($record.Service): $($record.Log)" }
    Write-Host "Aplicacion lista en $site"
    Start-Process $site
}

$sha = [Security.Cryptography.SHA256]::Create()
try { $key = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($root.ToLowerInvariant()))) }
finally { $sha.Dispose() }
$mutex = [Threading.Mutex]::new($false, "Local\YouTubeDownloader-$key")
$locked = $false
try {
    try { $locked = $mutex.WaitOne([TimeSpan]::FromMinutes(5)) }
    catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw 'Hay otra operacion en curso para este proyecto. Intentalo de nuevo.' }
    switch ($Accion) {
        'instalar' { Install-Local }
        'iniciar' { Start-Local }
        'detener' {
            $running = @(Get-RunningServices)
            if ($running.Count -eq 0) { Write-Host 'No hay servicios de iniciar.bat activos.' }
            try {
                foreach ($record in $running) { Stop-ServiceProcess $record }
            } finally { Save-Services @(Get-RunningServices) }
        }
    }
} catch {
    Write-Host "Error: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
