[CmdletBinding()]
param(
    [string]$EnvFile = "D:\ProjectsDocker\extrawork\.env.k8s.oms1",
    [string]$Image = "oms1:latest"
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "File $EnvFile not found. Create it as described in section 3.2 of K8S_FULL_SETUP.md."
}

$lines = @(Get-Content -LiteralPath $EnvFile)
if ($lines -match '^JWT_PRIVATE_KEY=\S') {
    Write-Host "JWT_PRIVATE_KEY is already configured in $EnvFile; file not changed."
    exit 0
}

$pythonCode = "from cryptography.hazmat.primitives.asymmetric import rsa; from cryptography.hazmat.primitives import serialization; k = rsa.generate_private_key(public_exponent=65537, key_size=2048); print(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode('ascii').strip())"
$pemLines = @(docker run --rm $Image python -c $pythonCode)
if ($LASTEXITCODE -ne 0 -or $pemLines.Count -eq 0 -or $pemLines[0] -ne "-----BEGIN PRIVATE KEY-----") {
    throw "Could not generate an RSA key with image $Image. Check that the image is built and loaded into kind."
}

# OMS1 expands literal \n back to PEM newlines, so the key is stored as one line.
$pemValue = $pemLines -join '\n'
$keyLine = "JWT_PRIVATE_KEY=$pemValue"
$updatedLines = [System.Collections.Generic.List[string]]@($lines | Where-Object { $_ -notmatch '^JWT_PRIVATE_KEY=' })
$adminIndex = -1
for ($i = 0; $i -lt $updatedLines.Count; $i++) {
    if ($updatedLines[$i] -match '^ADMIN_INITIAL_PASSWORD=') {
        $adminIndex = $i
        break
    }
}
if ($adminIndex -ge 0) {
    $updatedLines.Insert($adminIndex + 1, $keyLine)
}
else {
    $updatedLines.Add($keyLine)
}

$timestamp = Get-Date -Format "yyyyMMddHHmmss"
$backup = "$EnvFile.bak.$timestamp"
Copy-Item -LiteralPath $EnvFile -Destination $backup
Write-Host "Backup: $backup"

$tempFile = "$EnvFile.tmp"
$encoding = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllLines($tempFile, $updatedLines, $encoding)
Move-Item -LiteralPath $tempFile -Destination $EnvFile -Force
Write-Host "JWT_PRIVATE_KEY added to $EnvFile."
