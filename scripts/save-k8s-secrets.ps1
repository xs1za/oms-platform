[CmdletBinding()]
param(
    [string]$EnvFile = "D:\ProjectsDocker\extrawork\.env.k8s.oms1",
    [string]$Namespace = "oms"
)

$ErrorActionPreference = "Stop"

function Read-SecretObject {
    param([string]$Name)

    $json = kubectl -n $Namespace get secret $Name -o json 2>$null
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($json)) {
        throw "Cannot read secret $Namespace/$Name. Check kubectl context and namespace."
    }
    return $json | ConvertFrom-Json
}

function Get-SecretValue {
    param(
        $SecretObject,
        [string]$Key,
        [string]$SecretName
    )

    $encoded = $SecretObject.data.$Key
    if ([string]::IsNullOrWhiteSpace($encoded)) {
        return $null
    }
    return [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded))
}

if (Get-Command kubectl -ErrorAction SilentlyContinue) {
    $context = (kubectl config current-context 2>$null)
    if ($context -and $context -notmatch 'kind') {
        Write-Warning "Current kubectl context is '$context', not a kind cluster."
    }
}
else {
    throw "kubectl was not found in PATH."
}

$secretObjects = @{
    "oms1-secret" = Read-SecretObject "oms1-secret"
    "oms2-secret" = Read-SecretObject "oms2-secret"
    "oms3-secret" = Read-SecretObject "oms3-secret"
    "oms4-secret" = Read-SecretObject "oms4-secret"
    "oms5-secret" = Read-SecretObject "oms5-secret"
}

$mappings = @(
    [pscustomobject]@{ Key = "JWT_PRIVATE_KEY"; Secret = "oms1-secret"; SecretKey = "JWT_PRIVATE_KEY"; Multiline = $true }
    [pscustomobject]@{ Key = "POSTGRES_PASSWORD"; Secret = "oms1-secret"; SecretKey = "POSTGRES_PASSWORD"; Multiline = $false }
    [pscustomobject]@{ Key = "ADMIN_INITIAL_PASSWORD"; Secret = "oms1-secret"; SecretKey = "ADMIN_INITIAL_PASSWORD"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS2_SERVICE_SECRET"; Secret = "oms1-secret"; SecretKey = "OMS2_SERVICE_SECRET"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS3_SERVICE_SECRET"; Secret = "oms1-secret"; SecretKey = "OMS3_SERVICE_SECRET"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS4_SERVICE_SECRET"; Secret = "oms1-secret"; SecretKey = "OMS4_SERVICE_SECRET"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS5_SERVICE_SECRET"; Secret = "oms1-secret"; SecretKey = "OMS5_SERVICE_SECRET"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS2_SECRET_KEY"; Secret = "oms2-secret"; SecretKey = "SECRET_KEY"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS2_POSTGRES_PASSWORD"; Secret = "oms2-secret"; SecretKey = "POSTGRES_PASSWORD"; Multiline = $false }
    [pscustomobject]@{ Key = "PERSON_DATA_ENCRYPTION_KEY"; Secret = "oms2-secret"; SecretKey = "PERSON_DATA_ENCRYPTION_KEY"; Multiline = $false }
    [pscustomobject]@{ Key = "PERSON_IDENTIFIER_HMAC_KEY"; Secret = "oms2-secret"; SecretKey = "PERSON_IDENTIFIER_HMAC_KEY"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS3_POSTGRES_PASSWORD"; Secret = "oms3-secret"; SecretKey = "POSTGRES_PASSWORD"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS5_INTERNAL_SERVICE_SECRET"; Secret = "oms3-secret"; SecretKey = "OMS5_INTERNAL_SERVICE_SECRET"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS4_POSTGRES_PASSWORD"; Secret = "oms4-secret"; SecretKey = "POSTGRES_PASSWORD"; Multiline = $false }
    [pscustomobject]@{ Key = "OMS5_POSTGRES_PASSWORD"; Secret = "oms5-secret"; SecretKey = "POSTGRES_PASSWORD"; Multiline = $false }
)

$values = @{}
$missing = New-Object System.Collections.Generic.List[string]

foreach ($mapping in $mappings) {
    $secretObject = $secretObjects[$mapping.Secret]
    $value = Get-SecretValue $secretObject $mapping.SecretKey $mapping.Secret
    if ($null -eq $value -or $value -eq "") {
        $missing.Add("$($mapping.Secret)/$($mapping.SecretKey)")
        continue
    }
    if ($mapping.Multiline) {
        $value = ($value.Trim() -replace "`r?`n", '\n')
    }
    $values[$mapping.Key] = $value
}

$internalFromOms3 = $values["OMS5_INTERNAL_SERVICE_SECRET"]
$internalFromOms5 = Get-SecretValue $secretObjects["oms5-secret"] "OMS5_INTERNAL_SERVICE_SECRET" "oms5-secret"
if ($internalFromOms3 -and $internalFromOms5 -and $internalFromOms3 -ne $internalFromOms5) {
    throw "OMS5_INTERNAL_SERVICE_SECRET differs between oms3-secret and oms5-secret. Secrets not saved."
}
if ([string]::IsNullOrWhiteSpace($internalFromOms5)) {
    $missing.Add("oms5-secret/OMS5_INTERNAL_SERVICE_SECRET")
}

$lines = New-Object System.Collections.Generic.List[string]
$removed = 0
if (Test-Path -LiteralPath $EnvFile) {
    foreach ($line in [IO.File]::ReadAllLines($EnvFile)) {
        if ($line -match '^JWT_SECRET_KEY=') {
            $removed++
            continue
        }
        $lines.Add($line)
    }
}
else {
    $lines.Add("# OMS local secrets")
    $lines.Add("")
}

$updated = 0
$added = 0
foreach ($key in $values.Keys) {
    $newLine = "$key=$($values[$key])"
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^$([regex]::Escape($key))=") {
            $lines[$i] = $newLine
            $updated++
            $found = $true
            break
        }
    }
    if (-not $found) {
        $lines.Add($newLine)
        $added++
    }
}

$directory = Split-Path -Parent $EnvFile
if (-not (Test-Path -LiteralPath $directory)) {
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
}

if (Test-Path -LiteralPath $EnvFile) {
    $timestamp = Get-Date -Format "yyyyMMddHHmmss"
    $backup = "$EnvFile.bak.$timestamp"
    Copy-Item -LiteralPath $EnvFile -Destination $backup
    Write-Host "Backup: $backup"
}

$tempFile = "$EnvFile.tmp"
$encoding = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllLines($tempFile, $lines.ToArray(), $encoding)
Move-Item -LiteralPath $tempFile -Destination $EnvFile -Force

Write-Host "Saved $($values.Count) keys to $EnvFile (updated=$updated, added=$added, removed=$removed)."
if ($removed -gt 0) {
    Write-Host "Removed obsolete key JWT_SECRET_KEY from $EnvFile."
}

if ($missing.Count -gt 0) {
    Write-Warning "Missing Secret keys: $($missing -join ', ')"
    Write-Warning "The file was saved with the available keys. Recreate the missing keys before deleting the cluster."
    exit 1
}

Write-Host "All expected Secret keys were saved."
exit 0
