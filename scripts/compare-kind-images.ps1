<#
.SYNOPSIS
Сравнивает содержимое локальных Docker-образов с образами внутри kind node.

.DESCRIPTION
Сравнение идет по diff_id слоев (RootFS.Layers), а не по image ID: containerd 2.x
в kind node отдает в CRI другой дайджест, поэтому image ID локального Docker и
image ID из crictl не совпадают даже для одного и того же образа.

Для каждого образа скрипт считает sha256 от списка diff_id слоев на стороне Docker
и на стороне node. Совпадение означает, что в node лежит ровно та сборка, которая
есть локально.

Коды выхода: 0 - все образы совпали, 1 - есть расхождения или отсутствующие образы,
2 - проблема окружения (Docker не запущен, node container не найден).

.PARAMETER Cluster
Имя kind-кластера. По умолчанию oms-cluster.

.PARAMETER Images
Список образов для сравнения. По умолчанию oms1:latest ... oms5:latest.

.PARAMETER IncludeInfra
Добавляет к списку инфраструктурные образы кластера.

.PARAMETER Reload
Загружает в node образы со статусом MISMATCH или MISSING_IN_KIND через docker save и ctr images import,
затем пересчитывает сравнение. Используется тот же способ, что и для инфраструктурных образов:
kind load не работает для образов с attestation-манифестами.

.PARAMETER LocalOnly
Проверяет только локальные образы, кластер не требуется.

.EXAMPLE
.\platform\scripts\compare-kind-images.ps1

.EXAMPLE
.\platform\scripts\compare-kind-images.ps1 -IncludeInfra

.EXAMPLE
.\platform\scripts\compare-kind-images.ps1 -Reload
#>
[CmdletBinding()]
param(
    [string]$Cluster = "oms-cluster",
    [string[]]$Images,
    [switch]$IncludeInfra,
    [switch]$Reload,
    [switch]$LocalOnly
)

$ErrorActionPreference = "Stop"

$omsImages = @(
    "oms1:latest",
    "oms2:latest",
    "oms3:latest",
    "oms4:latest",
    "oms5:latest"
)

$infraImages = @(
    "postgres:16.4-bookworm",
    "postgis/postgis:16-3.4",
    "rabbitmq:3.13-management",
    "mailhog/mailhog:v1.0.1",
    "tchiotludo/akhq:0.25.1",
    "registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.14.0",
    "apache/kafka:3.7.0"
)

if (-not $Images -or $Images.Count -eq 0) {
    $Images = $omsImages
    if ($IncludeInfra) { $Images += $infraImages }
}

function Normalize-ImageRef {
    param([string]$Ref)

    $normalized = $Ref.Trim().ToLowerInvariant()
    $normalized = $normalized -replace '^docker\.io/', ''
    $normalized = $normalized -replace '^library/', ''

    $lastSegment = ($normalized -split '/')[-1]
    if ($lastSegment -notmatch ':') { $normalized = "$normalized`:latest" }

    return $normalized
}

function Get-ContentHash {
    param([string[]]$Layers)

    if (-not $Layers -or $Layers.Count -eq 0) { return $null }

    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes(($Layers -join "`n"))
        return (($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString("x2") }) -join '')
    }
    finally {
        $sha.Dispose()
    }
}

function Get-LocalImageInfo {
    param([string]$Ref)

    $raw = & docker image inspect --format '{{.Id}}|{{json .RootFS.Layers}}' $Ref 2>$null
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($raw)) { return $null }

    $parts = ($raw | Select-Object -First 1) -split '\|', 2
    $imageId = $parts[0] -replace '^sha256:', ''

    $layers = @()
    if ($parts.Count -gt 1 -and $parts[1]) { $layers = @($parts[1] | ConvertFrom-Json) }

    return [pscustomobject]@{
        ImageId     = $imageId
        ContentHash = Get-ContentHash $layers
    }
}

function Get-NodeImageIndex {
    param([string]$Node)

    $raw = & docker exec $Node crictl images -o json 2>$null
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($raw)) {
        Write-Host "Failed to list images inside '$Node' with crictl images -o json." -ForegroundColor Red
        exit 2
    }

    $index = @{}
    foreach ($image in ($raw | ConvertFrom-Json).images) {
        if (-not $image.id) { continue }
        if ($null -eq $image.repoTags) { continue }

        foreach ($tag in $image.repoTags) {
            if (-not $tag -or $tag -eq '<none>:<none>') { continue }
            $index[(Normalize-ImageRef $tag)] = $image.id
        }
    }

    return $index
}

function Get-NodeImageInfo {
    param([string]$Node, [string]$ImageId)

    if (-not $ImageId) { return $null }

    $raw = & docker exec $Node crictl inspecti -o json $ImageId 2>$null
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($raw)) { return $null }

    $inspected = $raw | ConvertFrom-Json
    $layers = @($inspected.info.imageSpec.rootfs.diff_ids)

    return [pscustomobject]@{
        ImageId     = ($inspected.status.id -replace '^sha256:', '')
        ContentHash = Get-ContentHash $layers
    }
}

function Get-Status {
    param($Local, $Node)

    if (-not $Local -and -not $Node) { return "ABSENT" }
    if (-not $Local) { return "NODE_ONLY" }
    if (-not $Node) { return "MISSING_IN_KIND" }
    if ($Local.ContentHash -and $Local.ContentHash -eq $Node.ContentHash) { return "OK" }
    return "MISMATCH"
}

function Format-ShortHash {
    param([string]$Value)
    if (-not $Value) { return "-" }
    if ($Value.Length -le 12) { return $Value }
    return $Value.Substring(0, 12)
}

$node = "$Cluster-control-plane"

if (-not $LocalOnly) {
    $containers = & docker ps -a --format '{{.Names}}'

    if ($containers -notcontains $node) {
        Write-Host "kind node container '$node' not found. Create the cluster first: kind create cluster --config platform/k8s/kind-cluster.yaml" -ForegroundColor Red
        exit 2
    }

    $running = & docker ps --format '{{.Names}}'
    if ($running -notcontains $node) {
        Write-Host "kind node container '$node' exists but is not running. Start it: docker start $node" -ForegroundColor Red
        exit 2
    }
}

$nodeIndex = @{}
if (-not $LocalOnly) { $nodeIndex = Get-NodeImageIndex $node }

$results = @()
foreach ($ref in $Images) {
    $local = Get-LocalImageInfo $ref
    $nodeId = if ($LocalOnly) { $null } else { $nodeIndex[(Normalize-ImageRef $ref)] }
    $nodeInfo = if ($nodeId) { Get-NodeImageInfo $node $nodeId } else { $null }

    $status = if ($LocalOnly) {
        if ($local) { "LOCAL" } else { "NOT_BUILT" }
    }
    else {
        Get-Status $local $nodeInfo
    }

    $results += [pscustomobject]@{
        Image    = $ref
        Local    = if ($local) { Format-ShortHash $local.ContentHash } else { "-" }
        Kind     = if ($nodeInfo) { Format-ShortHash $nodeInfo.ContentHash } else { "-" }
        Status   = $status
        LocalId  = if ($local) { $local.ImageId } else { $null }
        NodeId   = if ($nodeInfo) { $nodeInfo.ImageId } else { $null }
        HasLocal = [bool]$local
    }
}

if ($Reload -and -not $LocalOnly) {
    $reloadable = @($results | Where-Object {
        $_.HasLocal -and ($_.Status -eq "MISMATCH" -or $_.Status -eq "MISSING_IN_KIND")
    })

    foreach ($row in $reloadable) {
        Write-Host "Reloading $($row.Image) into $node ..."
        docker save $row.Image | docker exec --privileged -i $node ctr --namespace=k8s.io images import --snapshotter=overlayfs -
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "ctr images import for $($row.Image) exited with code $LASTEXITCODE"
        }
    }

    if ($reloadable.Count -gt 0) {
        $nodeIndex = Get-NodeImageIndex $node
        foreach ($row in $results) {
            $nodeId = $nodeIndex[(Normalize-ImageRef $row.Image)]
            $nodeInfo = if ($nodeId) { Get-NodeImageInfo $node $nodeId } else { $null }
            $local = Get-LocalImageInfo $row.Image

            $row.Local = if ($local) { Format-ShortHash $local.ContentHash } else { "-" }
            $row.Kind = if ($nodeInfo) { Format-ShortHash $nodeInfo.ContentHash } else { "-" }
            $row.Status = Get-Status $local $nodeInfo
            $row.LocalId = if ($local) { $local.ImageId } else { $null }
            $row.NodeId = if ($nodeInfo) { $nodeInfo.ImageId } else { $null }
        }
    }
}

$results | Select-Object Image, Local, Kind, Status | Format-Table -AutoSize

$problems = @($results | Where-Object { $_.Status -ne "OK" -and $_.Status -ne "LOCAL" -and $_.Status -ne "NODE_ONLY" })

if ($problems.Count -gt 0) {
    foreach ($row in $problems) {
        $localId = if ($row.LocalId) { Format-ShortHash $row.LocalId } else { "-" }
        $nodeShortId = if ($row.NodeId) { Format-ShortHash $row.NodeId } else { "-" }
        Write-Host ("{0}: docker={1} kind={2}" -f $row.Image, $localId, $nodeShortId) -ForegroundColor Yellow
    }

    Write-Host "Result: $($problems.Count) image(s) need attention. ABSENT - build or pull the image; MISMATCH or MISSING_IN_KIND - rerun with -Reload." -ForegroundColor Yellow
    exit 1
}

if ($LocalOnly) {
    Write-Host "Result: all images are built locally." -ForegroundColor Green
}
else {
    Write-Host "Result: all compared images match." -ForegroundColor Green
}

exit 0
