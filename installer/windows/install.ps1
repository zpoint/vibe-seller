# Vibe Seller — native Windows installer bootstrap.
#
# Downloads the latest VibeSeller-Setup.exe and runs it. One-liner
# (PowerShell):
#
#   irm https://dl.vibe-sellers.com/install.ps1 | iex
#
# Nightly channel (the rolling `nightly` prerelease; the tray's "Check
# for updates" then keeps it on nightly):
#
#   $env:VIBE_SELLER_CHANNEL = 'nightly'; irm https://dl.vibe-sellers.com/install.ps1 | iex
#
# Every download is tried from dl.vibe-sellers.com (a Cloudflare cache
# of GitHub, app/upstream.py) first and from GitHub itself if that
# fails, so neither being down stops an install.
#
# The downloaded installer is a per-user install that bundles its own
# Python, git + bash, and the claude CLI, and adds a system-tray
# launcher. No admin, no WSL.

$ErrorActionPreference = 'Stop'
# The progress bar slows Invoke-WebRequest down several-fold on a
# 700 MB download.
$ProgressPreference = 'SilentlyContinue'
$repo = 'zpoint/vibe-seller'
# VIBE_SELLER_MIRROR: another mirror base, or 'off' (as in the app);
# VIBE_SELLER_GITHUB_API: another GitHub API base (tests).
$mirror = if ($env:VIBE_SELLER_MIRROR) { $env:VIBE_SELLER_MIRROR.TrimEnd('/') } else { 'https://dl.vibe-sellers.com' }
$githubApi = if ($env:VIBE_SELLER_GITHUB_API) { $env:VIBE_SELLER_GITHUB_API.TrimEnd('/') } else { 'https://api.github.com' }
$useMirror = $mirror -notin @('off', '0', 'false', 'no')

function Get-Release([string]$endpoint) {
  $bases = @("$githubApi/repos/$repo")
  if ($useMirror) { $bases = @("$mirror/api") + $bases }
  foreach ($base in $bases) {
    try { return Invoke-RestMethod -TimeoutSec 30 "$base/$endpoint" }
    catch { Write-Host "  ($base unavailable, trying the next source)" }
  }
  throw "Could not read the release ($endpoint) from any source."
}

if ($env:VIBE_SELLER_CHANNEL -eq 'nightly') {
  Write-Host 'Finding the latest Vibe Seller nightly...'
  $rel = Get-Release 'releases/tags/nightly'
  $label = $rel.name
} else {
  Write-Host 'Finding the latest Vibe Seller release...'
  $rel = Get-Release 'releases/latest'
  $label = $rel.tag_name
}
$asset = $rel.assets |
  Where-Object { $_.name -eq 'VibeSeller-Setup.exe' } |
  Select-Object -First 1
if (-not $asset) {
  throw "No VibeSeller-Setup.exe in the release ($label)."
}

$out = Join-Path $env:TEMP 'VibeSeller-Setup.exe'
Write-Host "Downloading $($asset.name) ($label)..."
$sources = @($asset.browser_download_url)
if ($useMirror) { $sources = @("$mirror/release/$($rel.tag_name)/$($asset.name)") + $sources }
$done = $false
foreach ($src in $sources) {
  try {
    Invoke-WebRequest -Uri $src -OutFile $out
    if ((Get-Item $out).Length -eq $asset.size) { $done = $true; break }
    Write-Host "  (incomplete download from $src, trying the next source)"
  } catch {
    Write-Host "  ($src unavailable, trying the next source)"
  }
}
if (-not $done) { throw 'Could not download the installer from any source.' }

Write-Host 'Launching the installer...'
Start-Process -FilePath $out
