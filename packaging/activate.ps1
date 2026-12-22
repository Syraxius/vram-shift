# Activate a previously tested local package. Keep the prior version available for rollback.
param([Parameter(Mandatory)][string]$Stage)
$ErrorActionPreference = 'Stop'
$Stage = (Resolve-Path -LiteralPath $Stage).ProviderPath
$homeDir = Join-Path $env:LOCALAPPDATA 'NVSwitchboard'
if (!(Test-Path -LiteralPath $homeDir)) { $homeDir = Join-Path $env:LOCALAPPDATA 'VRAMShift' }
$catalog = Join-Path $homeDir 'apps.xml'
$manifest = Join-Path $Stage 'manifest.json'
$version = (Get-FileHash -LiteralPath $manifest).Hash.Substring(0,16).ToLowerInvariant()
$target = Join-Path $homeDir "versions\$version"
$exe = Join-Path $target 'VRAMShift.exe'
$archive = Join-Path $homeDir "rollback\$version"
$programs = [Environment]::GetFolderPath('Programs')
$linkPath = Join-Path $programs 'VRAMShift Unified Memory.lnk'
$oldLink = $linkPath
if (!(Test-Path -LiteralPath $oldLink)) { $oldLink = Join-Path $programs 'VRAMShift.lnk' }
if (!(Test-Path -LiteralPath $oldLink)) { $oldLink = Join-Path $programs 'NVSwitchboard.lnk' }
if (!(Test-Path -LiteralPath $oldLink)) { throw 'Use Setup for a fresh installation.' }
$previous = (New-Object -ComObject WScript.Shell).CreateShortcut($oldLink).TargetPath
$old = @(Get-Process -Name NVSwitchboard,VRAMShift -ErrorAction SilentlyContinue)
if ($old.Count -gt 1 -or ($old.Count -and $old[0].Path -ne $previous)) { throw 'Unexpected active launcher' }
if (Test-Path -LiteralPath "$homeDir\logs\nvsb-session.json") {
    $session = Get-Content -Raw -LiteralPath "$homeDir\logs\nvsb-session.json" | ConvertFrom-Json
    if (Get-Process -Id $session.broker -ErrorAction SilentlyContinue) { throw 'Managed session active. Retain the current version.' }
}
if (Test-Path -LiteralPath "$homeDir\runtime.json") {
    $session = Get-Content -Raw -LiteralPath "$homeDir\runtime.json" | ConvertFrom-Json
    if (Get-Process -Id $session.pid -ErrorAction SilentlyContinue) { throw 'Rust supervisor active. Retain the current version.' }
}
$hash = (Get-FileHash -LiteralPath $catalog).Hash
New-Item -ItemType Directory -Path $archive -Force | Out-Null
Copy-Item -LiteralPath $oldLink,$catalog -Destination $archive -Force
$activeCatalog = Join-Path $homeDir 'apps.v1.json'
if (Test-Path -LiteralPath $activeCatalog) {
    Copy-Item -LiteralPath $activeCatalog -Destination $archive -Force
    $activeHash = (Get-FileHash -LiteralPath $activeCatalog).Hash
}
$setup = [Reflection.Assembly]::LoadFile((Join-Path $Stage 'Setup.exe')).GetType('Setup',$true)
$identity = $setup.Assembly.GetType('Identity',$true).GetField('Hash').GetRawConstantValue()
if ((Get-FileHash -LiteralPath $manifest).Hash -ne $identity) { throw 'Manifest digest mismatch' }
$files = (Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json).files
if (-not (Test-Path -LiteralPath $target)) {
    New-Item -ItemType Directory -Path $target -Force | Out-Null
    foreach ($entry in $files.PSObject.Properties) {
        $item = [IO.Path]::GetFullPath((Join-Path $target $entry.Name))
        if (-not $item.StartsWith($target + '\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid package path' }
        New-Item -ItemType Directory -Path (Split-Path -Parent $item) -Force | Out-Null
        Copy-Item -LiteralPath (Join-Path $Stage $entry.Name) -Destination $item
    }
    Copy-Item -LiteralPath $manifest -Destination $target
}
$null = $setup.GetMethod('Inventory',[Reflection.BindingFlags]'Static, NonPublic').Invoke($null,[string[]]@($target))
& "$target\vramshiftctl.exe" check
if ($LASTEXITCODE) { throw 'Offline validation failed' }
& "$target\vramshiftctl.exe" status | Out-Null
if ($LASTEXITCODE) { throw 'Cannot read session' }
if ($old.Count) {
    $signal = [Threading.EventWaitHandle]::OpenExisting('Local\NVSwitchboard.Upgrade.v1')
    try { $null = $signal.Set() } finally { $signal.Dispose() }
    if (-not $old[0].WaitForExit(10000)) { throw 'Tray busy. Activation deferred.' }
}
try {
    $null = $setup.GetMethod('Shortcut',[Reflection.BindingFlags]'Static, NonPublic').Invoke($null,[string[]]@($linkPath,$target))
    $child = Start-Process -FilePath $exe -ArgumentList '--tray' -WorkingDirectory $target -WindowStyle Hidden -PassThru
    if ($child.WaitForExit(3000) -or $child.Path -ne $exe) { throw 'New tray not running' }
    $ready = [Threading.EventWaitHandle]::OpenExisting('Local\NVSwitchboard.Upgrade.v1')
    $ready.Dispose()
    if ((Get-FileHash -LiteralPath $catalog).Hash -ne $hash) { throw 'Catalog changed during activation' }
    if ($activeHash -and (Get-FileHash -LiteralPath $activeCatalog).Hash -ne $activeHash) { throw 'JSON catalog changed during activation' }
    if ($linkPath -ne $oldLink) { Remove-Item -LiteralPath $oldLink }
    Write-Output "Active $exe PID $($child.Id)"
} catch {
    if ($child -and -not $child.HasExited) { $child.Kill(); $child.WaitForExit() }
    if ($linkPath -ne $oldLink -and (Test-Path -LiteralPath $linkPath)) { Remove-Item -LiteralPath $linkPath }
    Copy-Item -LiteralPath (Join-Path $archive (Split-Path -Leaf $oldLink)) -Destination $oldLink -Force
    if ($old.Count) { Start-Process -FilePath $previous -ArgumentList '--tray' -WindowStyle Hidden }
    throw
}
