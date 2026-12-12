[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'Medium')]
param(
    # Without -Delete, this script only performs a WhatIf preview.
    [switch]$Delete
)

$ErrorActionPreference = 'Stop'
$projectRoot = (Get-Location).Path
if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'app_backend.py') -PathType Leaf) -or
    -not (Test-Path -LiteralPath (Join-Path $projectRoot 'logo-pack') -PathType Container)) {
    throw 'Run this script from the WitAnime-Downloader project root (where app_backend.py and logo-pack are located).'
}

# Reviewed assets no longer referenced by runtime code, specs, packaging allowlists, or the current UI.
# Paths are explicit; no wildcards, recursive deletion, or directory deletion are used.
$orphanFiles = @(
    'ui/icon-sparkle.png',
    'icon-pngs/dark/download-icon-sparkle-dark-1024.png',
    'icon-pngs/dark/download-icon-sparkle-dark-128.png',
    'icon-pngs/dark/download-icon-sparkle-dark-16.png',
    'icon-pngs/dark/download-icon-sparkle-dark-256.png',
    'icon-pngs/dark/download-icon-sparkle-dark-32.png',
    'icon-pngs/dark/download-icon-sparkle-dark-48.png',
    'icon-pngs/dark/download-icon-sparkle-dark-512.png',
    'icon-pngs/dark/download-icon-sparkle-dark-64.png',
    'icon-pngs/download-icon-1024.png',
    'icon-pngs/download-icon-128.png',
    'icon-pngs/download-icon-16.png',
    'icon-pngs/download-icon-256.png',
    'icon-pngs/download-icon-32.png',
    'icon-pngs/download-icon-48.png',
    'icon-pngs/download-icon-512.png',
    'icon-pngs/download-icon-64.png',
    'icon-pngs/download-icon-sparkle-1024.png',
    'icon-pngs/download-icon-sparkle-128.png',
    'icon-pngs/download-icon-sparkle-16.png',
    'icon-pngs/download-icon-sparkle-256.png',
    'icon-pngs/download-icon-sparkle-32.png',
    'icon-pngs/download-icon-sparkle-48.png',
    'icon-pngs/download-icon-sparkle-512.png',
    'icon-pngs/download-icon-sparkle-64.png',
    'icon-pngs/white/download-icon-sparkle-white-1024.png',
    'icon-pngs/white/download-icon-sparkle-white-128.png',
    'icon-pngs/white/download-icon-sparkle-white-16.png',
    'icon-pngs/white/download-icon-sparkle-white-256.png',
    'icon-pngs/white/download-icon-sparkle-white-32.png',
    'icon-pngs/white/download-icon-sparkle-white-48.png',
    'icon-pngs/white/download-icon-sparkle-white-512.png',
    'icon-pngs/white/download-icon-sparkle-white-64.png',
)

foreach ($relativePath in $orphanFiles) {
    $fullPath = Join-Path $projectRoot $relativePath
    if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) {
        Write-Host "[SKIP] Not found: $relativePath" -ForegroundColor DarkGray
        continue
    }

    if ($Delete) {
        if ($PSCmdlet.ShouldProcess($relativePath, 'Delete reviewed orphan icon file')) {
            Remove-Item -LiteralPath $fullPath -Force -ErrorAction Stop
            Write-Host "[DELETED] $relativePath" -ForegroundColor Green
        }
    }
    else {
        Write-Host "[DRY RUN] Would delete: $relativePath" -ForegroundColor Yellow
        Remove-Item -LiteralPath $fullPath -Force -WhatIf
    }
}

if (-not $Delete) {
    Write-Host "`nPreview only. Re-run with -Delete to remove the listed files." -ForegroundColor Cyan
}
else {
    Write-Host "`nFinished. Only the explicit file paths listed in this script were considered." -ForegroundColor Cyan
}
