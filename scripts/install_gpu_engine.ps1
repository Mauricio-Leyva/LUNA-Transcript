<#
.SYNOPSIS
    Installs a GPU-enabled whisper.cpp server into data\bin\whisper-gpu for LUNA Transcript.

.DESCRIPTION
    Downloads the prebuilt whisper.cpp server and the matching ROCm / Vulkan / CPU runtime
    published by Unsloth (github.com/unslothai/whisper.cpp + github.com/unslothai/llama.cpp),
    verifies their SHA-256 checksums and extracts them where LUNA auto-discovers them.
    After installation the "whisper-cpp" engine shows up as GPU (or CPU) in `luna doctor`
    and in the web UI, next to the faster-whisper engine.

    Windows x64 only. On Linux/NVIDIA use the Docker image or any whisper.cpp build
    (set LUNA_WHISPER_SERVER to its whisper-server binary).

.PARAMETER Backend
    rocm   AMD GPUs on Windows (RX 9000 / 7000 / 6000 series).
    vulkan Any Vulkan-capable GPU (small download, works on AMD and Intel too).
    cpu    No GPU acceleration, whisper.cpp on the CPU.

.PARAMETER Gfx
    ROCm target family: gfx120X (RX 9000 series, e.g. RX 9060/9070 XT), gfx110X (RX 7000),
    gfx103X (RX 6000), gfx1150 / gfx1151 (Strix Halo / Strix Point), gfx908 / gfx90a (Instinct).

.PARAMETER Dest
    Install folder. Defaults to <repo>\data\bin\whisper-gpu.

.PARAMETER Latest
    Resolve the newest published release pair from GitHub instead of the pinned, tested one.

.PARAMETER Force
    Reinstall even if whisper-server.exe is already installed.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_gpu_engine.ps1 -Backend rocm -Gfx gfx120X

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_gpu_engine.ps1 -Backend vulkan
#>
[CmdletBinding()]
param(
    [ValidateSet('rocm', 'vulkan', 'cpu')]
    [string]$Backend = 'rocm',

    [ValidateSet('gfx120X', 'gfx110X', 'gfx1150', 'gfx1151', 'gfx103X', 'gfx908', 'gfx90a')]
    [string]$Gfx = 'gfx120X',

    [string]$Dest = '',

    [switch]$Latest,

    [switch]$Force
)

$ErrorActionPreference = 'Stop'
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch { }
$ProgressPreference = 'SilentlyContinue'

# Pinned, tested release pair (verified on Windows 11 + AMD RX 9060 XT, December 2026).
$PinnedWhisperTag = 'v1.9.6-unsloth.22'
$PinnedLlamaTag = 'b13656-mix-4a00bd3'
$PinnedWhisperSha = '7486921c2ce6577a2a09bb98dc48a9e2673e800963eb1825df863f419d7c58d1'
$PinnedLlamaSha = @{
    'rocm-gfx120X' = 'c2c758e3fca05967183d57cb4f8cb8ac8ebb44ef518dae3e0a9b78a02cd602bc'
    'vulkan'       = 'ecbe0b3ad4b0532ced45e232c10f770a27bde6226dd7adf8ea30cda432f50a0a'
    'cpu'          = 'd5478f506094521913d99486af6ec134059f0d27fb37f189a6030cfe54318a09'
}

function Write-Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }
function Get-Sha256([string]$Path) { (Get-FileHash -Path $Path -Algorithm SHA256).Hash.ToLowerInvariant() }
function Get-Json([string]$Url) {
    $headers = @{ 'User-Agent' = 'luna-transcript-installer' }
    return Invoke-RestMethod -Uri $Url -Headers $headers
}
function Get-ArtifactHash($ShaDocument, [string]$AssetName) {
    $map = $ShaDocument.artifacts[0]
    $prop = $map.PSObject.Properties[$AssetName]
    if (-not $prop) { return $null }
    return [string]$prop.Value.sha256
}

if (-not $Dest) {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    $Dest = Join-Path $repoRoot 'data\bin\whisper-gpu'
}

$marker = Join-Path $Dest 'installed.json'
if ((Test-Path (Join-Path $Dest 'whisper-server.exe')) -and (Test-Path $marker) -and -not $Force) {
    Write-Host "whisper.cpp ya esta instalado en $Dest (usa -Force para reinstalar)." -ForegroundColor Green
    exit 0
}

# ---- resolve versions -------------------------------------------------------
$whisperTag = $PinnedWhisperTag
$llamaTag = $PinnedLlamaTag
$whisperAsset = "whisper-$whisperTag-windows-x64-slim.zip"
$whisperSha = $PinnedWhisperSha
switch ($Backend) {
    'vulkan' { $llamaAsset = "app-$llamaTag-windows-x64-vulkan.zip"; $runtimeKey = 'vulkan' }
    'cpu'    { $llamaAsset = "app-$llamaTag-windows-x64-cpu.zip"; $runtimeKey = 'cpu' }
    default  { $llamaAsset = "app-$llamaTag-windows-x64-rocm-$Gfx.zip"; $runtimeKey = "rocm-$Gfx" }
}
$llamaSha = $PinnedLlamaSha[$runtimeKey]

if ($Latest) {
    Write-Step 'Resolviendo las ultimas versiones publicadas en GitHub...'
    $release = Get-Json 'https://api.github.com/repos/unslothai/whisper.cpp/releases/latest'
    $whisperTag = [string]$release.tag_name
    $manifestAsset = $release.assets | Where-Object { $_.name -eq 'whisper-prebuilt-manifest.json' } | Select-Object -First 1
    if (-not $manifestAsset) { throw "No se encontro whisper-prebuilt-manifest.json en $whisperTag" }
    $manifest = Get-Json $manifestAsset.browser_download_url
    $artifact = $manifest.artifacts | Where-Object { $_.os -eq 'windows' -and $_.arch -eq 'x64' -and $_.asset -match 'slim\.zip$' } | Select-Object -First 1
    if (-not $artifact) { throw 'El manifiesto no contiene un artefacto windows-x64-slim' }
    $whisperAsset = [string]$artifact.asset
    $whisperSha = [string]$artifact.sha256
    $llamaTag = [string]$manifest.paired_llama_tag
    if (-not $llamaTag) { throw 'El manifiesto no indica paired_llama_tag' }
    switch ($Backend) {
        'vulkan' { $llamaAsset = "app-$llamaTag-windows-x64-vulkan.zip" }
        'cpu'    { $llamaAsset = "app-$llamaTag-windows-x64-cpu.zip" }
        default  { $llamaAsset = "app-$llamaTag-windows-x64-rocm-$Gfx.zip" }
    }
    $shaDoc = Get-Json "https://github.com/unslothai/llama.cpp/releases/download/$llamaTag/llama-prebuilt-sha256.json"
    $llamaSha = Get-ArtifactHash $shaDoc $llamaAsset
}
if (-not $llamaSha) {
    $shaDoc = Get-Json "https://github.com/unslothai/llama.cpp/releases/download/$llamaTag/llama-prebuilt-sha256.json"
    $llamaSha = Get-ArtifactHash $shaDoc $llamaAsset
}
if (-not $llamaSha) { throw "No se encontro el checksum SHA-256 de $llamaAsset" }

$whisperUrl = "https://github.com/unslothai/whisper.cpp/releases/download/$whisperTag/$whisperAsset"
$llamaUrl = "https://github.com/unslothai/llama.cpp/releases/download/$llamaTag/$llamaAsset"

Write-Host "Backend : $Backend$(if ($Backend -eq 'rocm') { " ($Gfx)" } else { '' })"
Write-Host "whisper : $whisperTag -> $whisperAsset"
Write-Host "runtime : $llamaTag -> $llamaAsset"
Write-Host "destino : $Dest"

$work = Join-Path ([System.IO.Path]::GetTempPath()) ("luna-gpu-" + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $work | Out-Null

try {
    $whisperZip = Join-Path $work $whisperAsset
    $llamaZip = Join-Path $work $llamaAsset

    Write-Step 'Descargando whisper-server (whisper.cpp)...'
    Invoke-WebRequest -Uri $whisperUrl -OutFile $whisperZip -UseBasicParsing
    $actual = Get-Sha256 $whisperZip
    if ($actual -ne $whisperSha.ToLowerInvariant()) {
        throw "SHA-256 incorrecto para $whisperAsset (esperado $whisperSha, obtenido $actual)"
    }
    Write-Host '    checksum OK' -ForegroundColor DarkGray

    Write-Step 'Descargando runtime (puede tardar unos minutos segun la conexion)...'
    Invoke-WebRequest -Uri $llamaUrl -OutFile $llamaZip -UseBasicParsing
    $actual = Get-Sha256 $llamaZip
    if ($actual -ne $llamaSha.ToLowerInvariant()) {
        throw "SHA-256 incorrecto para $llamaAsset (esperado $llamaSha, obtenido $actual)"
    }
    Write-Host '    checksum OK' -ForegroundColor DarkGray

    Write-Step 'Extrayendo...'
    $xWhisper = Join-Path $work 'whisper'
    $xLlama = Join-Path $work 'llama'
    Expand-Archive -Path $whisperZip -DestinationPath $xWhisper -Force
    Expand-Archive -Path $llamaZip -DestinationPath $xLlama -Force

    $exe = Get-ChildItem -Path $xWhisper -Recurse -Filter 'whisper-server.exe' | Select-Object -First 1
    if (-not $exe) { throw 'El paquete descargado no contiene whisper-server.exe' }
    $ggml = Get-ChildItem -Path $xLlama -Recurse -Filter 'ggml.dll' | Select-Object -First 1
    if (-not $ggml) { throw 'El paquete de runtime no contiene ggml.dll' }
    $llamaRoot = $ggml.Directory.FullName

    if (Test-Path $Dest) { Remove-Item -Path $Dest -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    Copy-Item -Path (Join-Path $llamaRoot '*') -Destination $Dest -Recurse -Force
    Copy-Item -Path (Join-Path $exe.Directory.FullName '*') -Destination $Dest -Recurse -Force

    $serverExe = Join-Path $Dest 'whisper-server.exe'
    if (-not (Test-Path $serverExe)) { throw 'La instalacion no genero whisper-server.exe' }
    if ($Backend -eq 'rocm' -and -not (Test-Path (Join-Path $Dest 'rocblas\library'))) {
        throw 'El runtime ROCm no incluye rocblas\library; revisa el backend y la familia -Gfx seleccionados.'
    }

    Write-Step 'Comprobando el motor...'
    # whisper-server writes its startup logs to stderr. Routing through cmd.exe keeps
    # Windows PowerShell 5.1 from turning those lines into noisy error records.
    $probeFile = Join-Path $work 'probe.txt'
    & cmd.exe /c "`"$serverExe`" --help > `"$probeFile`" 2>&1" | Out-Null
    $probe = ''
    if (Test-Path $probeFile) { $probe = Get-Content -Path $probeFile -Raw }
    $detected = ((($probe -split "`r?`n") | Where-Object { $_ -match 'ROCm|Vulkan|cuda_init|Device 0' } | Select-Object -First 4) -join [Environment]::NewLine).Trim()
    if ($detected) { Write-Host $detected -ForegroundColor DarkGray }

    $installedGfx = $null
    if ($Backend -eq 'rocm') { $installedGfx = $Gfx }
    $info = [ordered]@{
        installed_at  = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        backend       = $Backend
        gfx           = $installedGfx
        whisper_tag   = $whisperTag
        llama_tag     = $llamaTag
        whisper_asset = $whisperAsset
        llama_asset   = $llamaAsset
    }
    $info | ConvertTo-Json | Set-Content -Path $marker -Encoding UTF8

    Write-Host ''
    Write-Host "whisper.cpp instalado en $Dest" -ForegroundColor Green
    Write-Host 'Siguiente paso:  uv run luna doctor   (whisper-cpp debe aparecer como GPU)'
}
finally {
    Remove-Item -Path $work -Recurse -Force -ErrorAction SilentlyContinue
}
