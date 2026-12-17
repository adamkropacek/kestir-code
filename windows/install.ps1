[CmdletBinding()]
param([string]$Archive, [switch]$Restore, [string]$Source)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$programs = Join-Path $env:LOCALAPPDATA 'Programs'
$base = Join-Path $programs 'KESTIR CODE'
$legacyBase = Join-Path $programs 'KESTIR CODE Local'
$menu = [Environment]::GetFolderPath('Programs')
$link = Join-Path $menu 'KESTIR CODE.lnk'
$legacy = Join-Path $menu 'KESTIR CODE Local.lnk'
$previous = Join-Path $base 'previous.lnk'
$shell = New-Object -ComObject WScript.Shell
function Test-LocalTarget($path) {
    if (-not $path -or -not (Test-Path -LiteralPath $path -PathType Leaf)) { return $false }
    $full = [IO.Path]::GetFullPath($path)
    return (($full.StartsWith("$base\", [StringComparison]::OrdinalIgnoreCase) -and
             [IO.Path]::GetFileName($full) -eq 'KESTIR CODE.exe') -or
            ($full.StartsWith("$legacyBase\", [StringComparison]::OrdinalIgnoreCase) -and
             [IO.Path]::GetFileName($full) -eq 'KESTIR CODE Local.exe'))
}
$current = $null
foreach ($entry in $link, $legacy) {
    if (-not (Test-Path -LiteralPath $entry)) { continue }
    $old = $shell.CreateShortcut($entry)
    if (-not (Test-LocalTarget $old.TargetPath)) { throw 'The Start menu entry belongs to a different application.' }
    if ($current) { throw 'Both Start menu entries exist. No shortcuts changed.' }
    $current = $entry
}
function Disable-Entry($entry) {
    $saved = Join-Path $base ('disabled-' + [Guid]::NewGuid().ToString('N') + '.lnk')
    Move-Item -LiteralPath $entry -Destination $saved
}
function Confirm-Entry($entry, $target) {
    # Keep the original in Start until the replacement has been verified.
    $migrating = $current -and $current -ne $entry
    try {
        if ($shell.CreateShortcut($entry).TargetPath -ne $target) { throw 'Could not verify Start menu entry' }
        if ($migrating) { Disable-Entry $current }
    } catch {
        if ($migrating) { Disable-Entry $entry }
        throw
    }
}
if ($Restore) {
    if (Test-Path -LiteralPath $previous) {
        $backup = $shell.CreateShortcut($previous)
        if (-not (Test-LocalTarget $backup.TargetPath)) { throw 'Invalid previous installation' }
        # The previous installer always saved its product name in Description.
        $destination = if ($backup.Description -eq 'KESTIR CODE Local') { $legacy } else { $link }
        Copy-Item -LiteralPath $previous -Destination $destination -Force
        Confirm-Entry $destination $backup.TargetPath
        Write-Output 'Previous application restored in Start.'
    } elseif ($current) {
        Disable-Entry $current
        Write-Output 'Start entry disabled. Application and data kept.'
    }
    return
}
if (-not $Archive) { throw 'Specify a trusted local KESTIR CODE ZIP using -Archive.' }
# Optional explicit link to a local source checkout for in-app updates. Archives never carry it.
$sourceRoot = $null
if ($Source) {
    $sourceRoot = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $Source).ProviderPath)
    if ($sourceRoot.Length -gt 3) { $sourceRoot = $sourceRoot.TrimEnd('\') }
    if ($sourceRoot -notmatch '^[A-Za-z]:\\') { throw 'The source checkout must be on a local drive.' }
    foreach ($item in 'windows\build.ps1','windows\install.ps1','windows\update.py','macos\update.py') {
        if (-not (Test-Path -LiteralPath (Join-Path $sourceRoot $item) -PathType Leaf)) { throw 'Not a KESTIR CODE source checkout.' }
    }
    for ($dir = Get-Item -LiteralPath $sourceRoot -Force; $dir; $dir = $dir.Parent) {
        if (($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'The source checkout path must not contain links.' }
    }
}
$sha = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash
$versionDir = Join-Path $base $sha.Substring(0,16)
$binary = Join-Path $versionDir 'KESTIR CODE\KESTIR CODE.exe'
if (-not (Test-Path -LiteralPath $versionDir)) {
    [void][IO.Directory]::CreateDirectory($base)
    $staging = Join-Path $base ('stage-' + [Guid]::NewGuid().ToString('N').Substring(0,8))
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory((Resolve-Path -LiteralPath $Archive).Path, $staging)
    foreach ($item in 'KESTIR CODE.exe','python\python.exe','app\windows\desktop.py','app\index.html','WebView2Loader.dll') {
        if (-not (Test-Path -LiteralPath "$staging\KESTIR CODE\$item" -PathType Leaf)) { throw "Missing $item" }
    }
    if (Test-Path -LiteralPath "$staging\KESTIR CODE\source.json") { throw 'The archive must not link a source checkout.' }
    Move-Item -LiteralPath $staging -Destination $versionDir
}
if (-not (Test-LocalTarget $binary)) { throw 'Installation validation failed' }
$sourceFile = Join-Path (Split-Path -Parent $binary) 'source.json'
if ($sourceRoot) {
    [IO.File]::WriteAllText($sourceFile, (@{ root = $sourceRoot } | ConvertTo-Json -Compress))
    Write-Output 'Updates from the local source checkout enabled.'
} elseif (Test-Path -LiteralPath $sourceFile) {
    Remove-Item -LiteralPath $sourceFile
}
if ($current) {
    if ($current -eq $link -and $old.TargetPath -eq $binary) { Write-Output 'Already installed.'; return }
    Copy-Item -LiteralPath $current -Destination $previous -Force
}
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $binary
$shortcut.WorkingDirectory = Split-Path -Parent $binary
$shortcut.Description = 'KESTIR CODE'
$shortcut.IconLocation = "$binary,0"
$shortcut.Save()
Confirm-Entry $link $binary
Write-Output "Installed: $binary"
