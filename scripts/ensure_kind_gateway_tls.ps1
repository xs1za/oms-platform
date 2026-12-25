param(
    [string]$Namespace = 'oms',
    [string]$SecretName = 'oms-gateway-tls'
)

$ErrorActionPreference = 'Stop'

if (-not (Get-Command mkcert -ErrorAction SilentlyContinue)) {
    throw 'mkcert is required. Install mkcert and rerun this script.'
}
if (-not (Get-Command kubectl -ErrorAction SilentlyContinue)) {
    throw 'kubectl is required and must target the intended kind cluster.'
}

mkcert -install
if ($LASTEXITCODE -ne 0) {
    throw "mkcert -install failed with exit code $LASTEXITCODE."
}

kubectl get namespace $Namespace *> $null
if ($LASTEXITCODE -ne 0) {
    throw "Namespace '$Namespace' does not exist. Apply platform/k8s/namespace.yaml first."
}

$workDir = Join-Path ([System.IO.Path]::GetTempPath()) ('oms-gateway-tls-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $workDir | Out-Null
$certPath = Join-Path $workDir 'oms.test.pem'
$keyPath = Join-Path $workDir 'oms.test-key.pem'

try {
    mkcert -cert-file $certPath -key-file $keyPath '*.oms.test' 'oms.test'
    if ($LASTEXITCODE -ne 0) {
        throw "mkcert certificate generation failed with exit code $LASTEXITCODE."
    }

    kubectl create secret tls $SecretName `
        --namespace $Namespace `
        --cert $certPath `
        --key $keyPath `
        --dry-run=client `
        -o yaml | kubectl apply -f -
    if ($LASTEXITCODE -ne 0) {
        throw "Creating/updating TLS Secret '$Namespace/$SecretName' failed with exit code $LASTEXITCODE."
    }
}
finally {
    Remove-Item -LiteralPath $workDir -Recurse -Force -ErrorAction SilentlyContinue
}
