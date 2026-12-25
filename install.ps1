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

    if ($env:OS -ne 'Windows_NT') { return 'On Linux and macOS use install.sh.' }
    foreach ($app in $Chosen) {
        if ((@('all') + $apps) -cnotcontains $app) { return "Unknown app `"$app`". Choose from: all $apps." }
    }
    # PowerShell reads [ and ] in a path as wildcards, so it would check the wrong folder.
    if ($PWD.ProviderPath -match '[\[\]]') { return 'This path has [ or ] in it: run this in another folder.' }
    # Either would make Compose read another project's files instead of this folder's.
    if ($env:COMPOSE_FILE -or $env:COMPOSE_ENV_FILES) { return 'Unset COMPOSE_FILE and COMPOSE_ENV_FILES, then run this again.' }

    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { return 'Docker is not installed: https://docs.docker.com/get-docker/' }
    docker info 2>&1 | Out-Null
    if ($LASTEXITCODE) { return 'Docker is not running: start Docker Desktop and run this again.' }
    docker compose version 2>&1 | Out-Null
    if ($LASTEXITCODE) { return 'Docker Compose v2 is needed.' }

    $here = Join-Path $PWD.ProviderPath 'docker-compose.yml'
    if ((Test-Path $here) -and (Select-String -Path $here -Pattern 'OMNIKRUX_JOIN_KEY' -Quiet)) {
        return 'This is an OmniKrux folder: run this from the folder above it (cd ..), with this one named omnikrux.'
    }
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
        $found = Get-Content $envFile | Select-String "^\s*(?:export\s+)?$name\s*=\s*(.*)$" | Select-Object -Last 1
        if ($found) { ($found.Matches[0].Groups[1].Value -replace '\s#.*$').Trim().Trim('"', "'") } else { '' }
    }
    # Adds NAME=value unless .env already has a value for NAME. Never changes a line.
    function Add-EnvValue($name, $value) {
        if (Get-EnvValue $name) { return }
        $text = [IO.File]::ReadAllText($envFile)
        $start = if ($text -and -not $text.EndsWith("`n")) { "`n" } else { '' }
        [IO.File]::AppendAllText($envFile, "$start$name=$value`n")
    }

    # Apps this install already has are updated with it.
    $all = @($Chosen) + @(docker ps -a --filter "label=com.docker.compose.project=$project" --format '{{.Names}}' |
        ForEach-Object { $_ -replace "^$([regex]::Escape($project))-" -replace '-\d+$' } |
        Where-Object { $apps -ccontains $_ })
    $all = @($all | Where-Object { $_ } | Select-Object -Unique)
    if (-not $all) { $all = @('kubernetes') }
    $profiles = @($all | ForEach-Object { '--profile'; $_ })

    if ((($all -contains 'kubernetes') -or ($all -contains 'all')) -and -not (Test-Path (Join-Path $HOME '.kube\config'))) {
        Write-Host 'No kubeconfig at ~\.kube\config: OmniKrux starts without clusters, add them in Settings.'
    }

    New-Item -ItemType Directory -Force $folder -ErrorAction Stop | Out-Null
    # While this is the process's own folder, Windows lets nobody rename it or a folder above it (a junction is not held).
    [Environment]::CurrentDirectory = $folder
    # Whoever can write to the folder decides what Docker runs. A planted folder or file belongs to
    # whoever planted it; one whose owner cannot be read is refused too. The folder is locked before
    # its files are checked. An owner says who made a file, not who changed it before the lock.
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    function Test-Mine($item) {
        if ($item.PSIsContainer -and $item.LinkType) { return $false }
        try {
            $owner = (Get-Acl -LiteralPath $item.FullName -ErrorAction Stop).GetOwner([Security.Principal.SecurityIdentifier]).Value
        } catch { return $false }
        @($me, 'S-1-5-18', 'S-1-5-32-544') -contains $owner
    }
    $refusal = "is a link or someone else's: run this in a folder of your own."
    if (-not (Test-Mine (Get-Item $folder -Force))) { return "$folder $refusal" }
    # Only this user, Windows and administrators may change what is in the folder.
    icacls $folder /inheritance:r /grant:r "*${me}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
    # /grant:r replaces only the accounts it names, so read back that nobody else is left.
    $others = $LASTEXITCODE -or @((Get-Acl -LiteralPath $folder -ErrorAction Stop).GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]) |
        Where-Object { @($me, 'S-1-5-18', 'S-1-5-32-544') -notcontains $_.IdentityReference.Value })
    if ($others) { return "Other accounts have rights on ${folder}. If you trust what is in it, run: icacls `"$folder`" /reset, then run this again." }
    foreach ($item in @(Get-ChildItem $folder -Force -ErrorAction Stop)) {
        if (-not (Test-Mine $item)) { return "$($item.FullName) $refusal" }
    }

    $saved = Get-EnvValue 'OMNIKRUX_PORT'
    $port = if ($env:OMNIKRUX_PORT) { $env:OMNIKRUX_PORT } elseif ($saved) { $saved } else { '8080' }
    $hint = if ($saved) { "change OMNIKRUX_PORT in $envFile" } else { 'set $env:OMNIKRUX_PORT to another, for example 8090, and run again' }
    if (-not (docker ps -q @hubFilter)) {
        $client = New-Object Net.Sockets.TcpClient
        $taken = try { $client.Connect('127.0.0.1', [int]$port); $true } catch { $false } finally { $client.Close() }
        if ($taken) { return "Port $port is taken: $hint." }
    }

    $saved = if ((Get-EnvValue 'OMNIKRUX_SOURCE') -match '#(.*)$') { $Matches[1] } else { '' }
    $ref = if ($env:OMNIKRUX_REF) { $env:OMNIKRUX_REF } elseif ($saved) { $saved } else { 'main' }
    if ($saved -and $ref -cne $saved) {
        return "This install follows `"$saved`": for `"$ref`", change OMNIKRUX_SOURCE in $envFile and delete docker-compose.yml."
    }
    # ".." would lead out of the repository.
    if ($ref -match '\.\.|[^A-Za-z0-9._/-]') { return 'Bad OMNIKRUX_REF.' }

    $compose = Join-Path $folder 'docker-compose.yml'
    if (Test-Path $compose) { Write-Host "Using the docker-compose.yml in $folder." } else {
        try {
            Invoke-WebRequest "https://raw.githubusercontent.com/$repo/$ref/docker-compose.yml" -UseBasicParsing -OutFile "$compose.part" -ErrorAction Stop
        } catch { return "Could not download docker-compose.yml of `"$ref`": $($_.Exception.Message)" }
        Move-Item "$compose.part" $compose -ErrorAction Stop
    }

    if (-not (Test-Path $envFile)) { New-Item -ItemType File $envFile -ErrorAction Stop | Out-Null }
    # .env holds the keys: only this user may read it, set before a key goes in.
    # /reset first: an entry someone added by hand would survive /grant:r.
    icacls $envFile /reset | Out-Null
    icacls $envFile /inheritance:r /grant:r "*${me}:F" | Out-Null
    if ($LASTEXITCODE) { Write-Host "Could not limit who reads $envFile." }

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
        if ($LASTEXITCODE) { return 'Docker Compose could not start OmniKrux, see above. If an app is new, delete docker-compose.yml and run again.' }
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
$was = [Environment]::CurrentDirectory
try { $problem = Install-OmniKrux @($args | ForEach-Object { $_ }) }
catch { $problem = "$_" }
finally { [Environment]::CurrentDirectory = $was }
if ($problem) {
    Write-Host $problem -ForegroundColor Red
    if ($PSCommandPath) { exit 1 }
}
