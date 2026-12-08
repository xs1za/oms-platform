[CmdletBinding()]
param(
    [string]$EnvFile = "D:\ProjectsDocker\extrawork\.env.k8s.oms1",
    [string]$Namespace = "oms",
    [switch]$Rotate,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

function Read-EnvValue {
    param([string]$Path, [string]$Key)

    if (-not (Test-Path -LiteralPath $Path)) {
        return $null
    }
    foreach ($line in [IO.File]::ReadAllLines($Path)) {
        if ($line -match "^$([regex]::Escape($Key))=(.*)$") {
            return $matches[1]
        }
    }
    return $null
}

function Set-EnvValue {
    param([string]$Path, [string]$Key, [string]$Value)

    $lines = New-Object System.Collections.Generic.List[string]
    if (Test-Path -LiteralPath $Path) {
        foreach ($line in [IO.File]::ReadAllLines($Path)) {
            $lines.Add($line)
        }
    }
    else {
        $lines.Add("# OMS local secrets")
        $lines.Add("")
    }

    $newLine = "$Key=$Value"
    $updated = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^$([regex]::Escape($Key))=") {
            $lines[$i] = $newLine
            $updated = $true
            break
        }
    }
    if (-not $updated) {
        $lines.Add($newLine)
    }

    $directory = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $directory)) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }

    if (Test-Path -LiteralPath $Path) {
        $timestamp = Get-Date -Format "yyyyMMddHHmmss"
        Copy-Item -LiteralPath $Path -Destination "$Path.bak.$timestamp"
    }

    $tempFile = "$Path.tmp"
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::WriteAllLines($tempFile, $lines.ToArray(), $encoding)
    Move-Item -LiteralPath $tempFile -Destination $Path -Force
}

if (-not (Get-Command kubectl -ErrorAction SilentlyContinue)) {
    throw "kubectl was not found in PATH."
}

$context = (kubectl config current-context 2>$null)
if ($context -and $context -notmatch 'kind') {
    Write-Warning "Current kubectl context is '$context', not a kind cluster."
}

$existing = Read-EnvValue $EnvFile "OMS5_INTERNAL_SERVICE_SECRET"
$needsGenerate = $Rotate -or [string]::IsNullOrWhiteSpace($existing) -or $existing.Length -lt 32 -or $existing -like "change-me*"

if ($needsGenerate) {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $value = -join ($bytes | ForEach-Object { $_.ToString("x2") })
    Write-Host "OMS5_INTERNAL_SERVICE_SECRET: generated, length=$($value.Length)."
}
else {
    $value = $existing
    Write-Host "OMS5_INTERNAL_SERVICE_SECRET: using existing value from $EnvFile, length=$($value.Length)."
}

if ($DryRun) {
    Write-Host "Dry run: env file, Secrets and deployments were not changed."
    exit 0
}

if ($needsGenerate) {
    Set-EnvValue $EnvFile "OMS5_INTERNAL_SERVICE_SECRET" $value
    Write-Host "Updated $EnvFile."
}

$encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($value))
$patch = @{ data = @{ OMS5_INTERNAL_SERVICE_SECRET = $encoded } } | ConvertTo-Json -Compress

foreach ($secretName in @("oms3-secret", "oms5-secret")) {
    kubectl -n $Namespace patch secret $secretName --type merge -p $patch | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Could not patch Secret $Namespace/$secretName."
    }
    Write-Host "Patched Secret $Namespace/$secretName."
}

kubectl -n $Namespace rollout restart deployment/oms3 deployment/oms5 | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Could not restart OMS3 and OMS5."
}

kubectl -n $Namespace rollout status deployment/oms3 --timeout=180s
if ($LASTEXITCODE -ne 0) {
    throw "OMS3 did not become ready."
}
kubectl -n $Namespace rollout status deployment/oms5 --timeout=180s
if ($LASTEXITCODE -ne 0) {
    throw "OMS5 did not become ready."
}

$oms5Length = (kubectl -n $Namespace exec deploy/oms5 -- python -c "from app.settings import settings; print(len(settings.oms5_internal_service_secret or ''))").Trim()
$oms3Length = (kubectl -n $Namespace exec deploy/oms3 -- python -c "from app.settings import settings; print(len(settings.oms5_internal_service_secret or ''))").Trim()

if ($LASTEXITCODE -ne 0 -or [int]$oms5Length -le 0 -or [int]$oms3Length -le 0) {
    throw "OMS5_INTERNAL_SERVICE_SECRET is not visible in OMS3 or OMS5."
}

Write-Host "OMS5_INTERNAL_SERVICE_SECRET is configured. OMS5 length=$oms5Length, OMS3 length=$oms3Length."
exit 0
