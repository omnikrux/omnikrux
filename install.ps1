# Installs OmniKrux with Docker Compose from Windows PowerShell. It makes a folder "omnikrux"
# here, gets docker-compose.yml, writes the join keys that are missing into .env, starts the apps
# and waits until the hub answers. Running it again keeps every key and every volume.
#   .\install.ps1                        the hub and Kubernetes
#   .\install.ps1 monitoring calendar    add apps
#   .\install.ps1 all                    every app
# Settings, as environment variables:
#   OMNIKRUX_REF    the branch or tag to install (default main)
#   OMNIKRUX_PORT   the port on this machine (default 8080)

function Install-OmniKrux([string[]]$Chosen) {
    $repo = 'omnikrux/omnikrux'
    $apps = 'kubernetes', 'monitoring', 'email', 'calendar', 'infra', 'compliance', 'secops', 'assistant', 'agents'
    $ProgressPreference = 'SilentlyContinue'

    $profiles = @()
    foreach ($app in $Chosen) {
        if ((@('all') + $apps) -cnotcontains $app) { return "Unknown app `"$app`". Choose from: all $apps." }
        $profiles += '--profile', $app
    }
    if (-not $profiles) { $profiles = '--profile', 'kubernetes' }

    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { return 'Docker is not installed: https://docs.docker.com/get-docker/' }
    docker info 2>&1 | Out-Null
    if ($LASTEXITCODE) { return 'Docker is not running: start Docker Desktop and run this again.' }
    docker compose version 2>&1 | Out-Null
    if ($LASTEXITCODE) { return 'Docker Compose v2 is needed.' }

    $folder = Join-Path $PWD.ProviderPath 'omnikrux'
    $envFile = Join-Path $folder '.env'
    $project = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { 'omnikrux' }
    $hubFilter = '--filter', "label=com.docker.compose.project=$project", '--filter', 'label=com.docker.compose.service=hub'
    if (-not (Test-Path $envFile) -and (docker ps -aq @hubFilter)) {
        return 'OmniKrux is already installed from another folder: run this again from where you ran it first.'
    }

    # The value .env holds for a name, empty when it has none.
    function Get-EnvValue($name) {
        if (-not (Test-Path $envFile)) { return '' }
        $found = Get-Content $envFile | Select-String "^\s*$name\s*=\s*(.*)$" | Select-Object -Last 1
        if ($found) { $found.Matches[0].Groups[1].Value.Trim(' ', '"', "'") } else { '' }
    }
    # Adds NAME=value unless .env already has a value for NAME. Never changes a line.
    function Add-EnvValue($name, $value) {
        if (Get-EnvValue $name) { return }
        $text = [IO.File]::ReadAllText($envFile)
        $start = if ($text -and -not $text.EndsWith("`n")) { "`n" } else { '' }
        [IO.File]::AppendAllText($envFile, "$start$name=$value`n")
    }

    $port = $env:OMNIKRUX_PORT
    if (-not $port) { $port = Get-EnvValue 'OMNIKRUX_PORT' }
    if (-not $port) { $port = '8080' }
    if (-not (docker ps -q @hubFilter)) {
        $client = New-Object Net.Sockets.TcpClient
        $taken = try { $client.Connect('127.0.0.1', [int]$port); $true } catch { $false } finally { $client.Close() }
        if ($taken) { return "Port $port is taken: set `$env:OMNIKRUX_PORT to another, for example 8090, and run again." }
    }

    if (-not (Test-Path (Join-Path $HOME '.kube\config'))) {
        Write-Host 'No kubeconfig at ~\.kube\config: OmniKrux starts without clusters, add them in Settings.'
    }

    New-Item -ItemType Directory -Force $folder -ErrorAction Stop | Out-Null
    $ref = if ($env:OMNIKRUX_REF) { $env:OMNIKRUX_REF } else { 'main' }
    $compose = Join-Path $folder 'docker-compose.yml'
    if (-not (Test-Path $compose)) {
        try {
            Invoke-WebRequest "https://raw.githubusercontent.com/$repo/$ref/docker-compose.yml" -UseBasicParsing -OutFile "$compose.part" -ErrorAction Stop
        } catch { return "Could not download docker-compose.yml of `"$ref`": $($_.Exception.Message)" }
        Move-Item "$compose.part" $compose -ErrorAction Stop
    }

    if (-not (Test-Path $envFile)) { New-Item -ItemType File $envFile -ErrorAction Stop | Out-Null }
    # .env holds the keys: only this user may read it, set before a key goes in.
    if ($env:OS -eq 'Windows_NT') {
        $user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        icacls $envFile /inheritance:r /grant:r "*${user}:F" | Out-Null
        if ($LASTEXITCODE) { Write-Host "Could not limit who reads $envFile." }
    } else { chmod 600 $envFile }

    # Without a clone next to it, Compose builds from the public repository.
    if (-not (Test-Path (Join-Path $folder 'Dockerfile'))) { Add-EnvValue 'OMNIKRUX_SOURCE' "https://github.com/$repo.git#$ref" }
    foreach ($name in 'OMNIKRUX_PORT', 'OMNIKRUX_PORT_FORWARD_HOST', 'OMNIKRUX_PORT_FORWARD_PORTS', 'OMNIKRUX_IMAGES', 'OMNIKRUX_TAG') {
        $value = [Environment]::GetEnvironmentVariable($name)
        if ($value) { Add-EnvValue $name $value }
    }
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    foreach ($app in $apps) {
        $name = "OMNIKRUX_JOIN_KEY_$($app.ToUpperInvariant())"
        if (Get-EnvValue $name) { continue }
        $bytes = New-Object byte[] 32
        $random.GetBytes($bytes)
        Add-EnvValue $name ([BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant())
    }

    # Ready images, once they exist: set OMNIKRUX_IMAGES and Compose pulls instead of building.
    # The outer @() keeps one item a list: splatting a string passes it letter by letter.
    $build = @(if (-not ($env:OMNIKRUX_IMAGES -or (Get-EnvValue 'OMNIKRUX_IMAGES'))) { '--build' })
    Write-Host 'Starting OmniKrux. The first build takes several minutes.'
    Push-Location $folder
    try {
        docker compose @profiles up -d @build | Out-Host
        if ($LASTEXITCODE) { return 'Docker Compose could not start OmniKrux, see above.' }
    } finally { Pop-Location }

    $up = $false
    foreach ($try in 1..90) {
        try {
            Invoke-WebRequest "http://127.0.0.1:$port/api/health" -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop | Out-Null
            $up = $true; break
        } catch { Start-Sleep 2 }
    }
    if (-not $up) { return "The hub does not answer yet: check `"docker compose logs hub`" in $folder." }
    Write-Host ''
    Write-Host "OmniKrux is at http://localhost:$port"
    Write-Host 'On a new install it asks for the setup code. Read it with:'
    Write-Host "  cd `"$folder`"; docker compose logs hub | Select-String `"Setup code`""
}

# A problem comes back as one line. Exit only when run from a file: piped to iex it would close
# the person's window.
$problem = Install-OmniKrux @($args | ForEach-Object { $_ })
if ($problem) {
    Write-Host $problem -ForegroundColor Red
    if ($PSCommandPath) { exit 1 }
}
