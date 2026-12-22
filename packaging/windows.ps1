param([string]$DesktopExe = "$PSScriptRoot\..\desktop\src-tauri\target\release\vramshift-desktop.exe",
      [string]$Work = "$env:LOCALAPPDATA\VRAMShift-Dev", [string]$Revision = "development",
      [string]$ControllerExe = '',
      [string]$SigningThumbprint = '',
      [string]$TimestampUrl = '',
      [string]$NativeDll = "$PSScriptRoot\..\build\nvsb-apps.dll",
      [ValidatePattern('^[a-z0-9-]+$')][string]$BuildName = 'package-native')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
function Protect-ReleaseBinary([string]$Path) {
    if (!$SigningThumbprint) { return }
    if ($SigningThumbprint -notmatch '^[a-fA-F0-9]{40}$' -or $TimestampUrl -notmatch '^https://') {
        throw 'Supply a certificate thumbprint and HTTPS timestamp provider.'
    }
    & signtool.exe sign /sha1 $SigningThumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $Path
    if ($LASTEXITCODE) { throw "Signing failed for $Path" }
    & signtool.exe verify /pa /all /tw $Path
    if ($LASTEXITCODE) { throw "Signature verification failed for $Path" }
}
if (!$SigningThumbprint) { Write-Warning 'No Authenticode signature. Verify the GitHub attestation for public downloads.' }
$lean = Join-Path $Work 'lean-4.37.1-windows'
# Keep the developer's live policy executable untouched during a package build.
$native = Join-Path $Work $BuildName
$stage = Join-Path $Work ('package-' + [guid]::NewGuid().ToString('N'))
foreach ($dir in $Work,$native,$stage,"$stage\build","$stage\experiment","$stage\notices") {
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
}
function Get-PinnedFile([string]$Name, [string]$Hash, [string]$Url) {
    $path = Join-Path $Work $Name
    if (!(Test-Path -LiteralPath $path)) {
        & curl.exe -q -fsSL --retry 3 -o "$path.tmp" $Url
        if ($LASTEXITCODE) { throw "Download failed for $Name" }
        Move-Item -LiteralPath "$path.tmp" -Destination $path
    }
    if ((Get-FileHash -LiteralPath $path).Hash -ne $Hash) { throw "Invalid SHA256 for $Name" }
    return $path
}
$archive = Get-PinnedFile 'lean-4.37.1-windows.zip' '9d68c16e1b2c98cc7ffd6540ffaa1c4bc58cb0690263a7d7c892fe9d329df463' 'https://github.com/leanprover/lean4/releases/download/v4.37.1/lean-4.37.1-windows.zip'
if (!(Test-Path -LiteralPath "$lean\bin\lake.exe")) {
    & tar.exe -xf $archive -C $Work
    if ($LASTEXITCODE) { throw 'Lean extraction failed' }
}
if (!$ControllerExe) {
    & cargo test --locked --manifest-path "$root\runtime\Cargo.toml"
    if ($LASTEXITCODE) { throw 'Rust tests failed' }
    & cargo build --locked --release --manifest-path "$root\runtime\Cargo.toml"
    if ($LASTEXITCODE) { throw 'Rust controller build failed' }
    $ControllerExe = "$root\runtime\target\release\vramshiftctl.exe"
}
Copy-Item -LiteralPath $ControllerExe -Destination "$stage\vramshiftctl.exe"
foreach ($file in 'VRAMShift','VRAMShift.lean','Main.lean','lean-toolchain','lakefile.toml','lake-manifest.json') {
    Copy-Item -Recurse -LiteralPath (Join-Path $root $file) -Destination $native -Force
}
Push-Location $native
$originalPath = $env:PATH
try {
    $env:PATH = "$lean\bin;$originalPath"
    & "$lean\bin\lake.exe" build vramshift-policy
    if ($LASTEXITCODE) { throw 'Native Lean build failed' }
} finally { Pop-Location; $env:PATH = $originalPath }
& "$root\tray\build.ps1" -Portable
Copy-Item -LiteralPath $DesktopExe -Destination "$stage\VRAMShift.exe"
$loader = Join-Path (Split-Path -Parent $DesktopExe) 'WebView2Loader.dll'
if (Test-Path -LiteralPath $loader) { Copy-Item -LiteralPath $loader -Destination $stage }
Copy-Item -LiteralPath "$native\.lake\build\bin\vramshift-policy.exe" -Destination "$stage\build"
Copy-Item -LiteralPath $NativeDll -Destination "$stage\build\nvsb-apps.dll"
Copy-Item -LiteralPath "$lean\LICENSE","$lean\LICENSES","$root\build\MinHook-LICENSE.txt" -Destination "$stage\notices"
# Only the Basalt integration calls Python APIs inside the external app.
Copy-Item -LiteralPath "$root\experiment\basalt_host.py" -Destination "$stage\experiment"
Copy-Item -LiteralPath "$root\LICENSE","$root\NOTICE" -Destination $stage
Copy-Item -LiteralPath "$root\packaging\licenses\runtime.md" -Destination "$stage\notices"
$notice = Join-Path (Split-Path -Parent $DesktopExe) 'desktop-notices.json'
if (Test-Path -LiteralPath $notice) {
    Copy-Item -LiteralPath $notice -Destination "$stage\notices\desktop.json"
} else {
    & python "$PSScriptRoot\notices.py" x86_64-pc-windows-msvc "$stage\notices\desktop.json"
    if ($LASTEXITCODE) { throw 'Desktop dependency inventory failed' }
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $compiler /nologo /warnaserror+ /platform:x64 /target:winexe /optimize+ "/out:$stage\HardwareCheck.exe" "/win32icon:$root\desktop\src-tauri\icons\icon.ico" "$PSScriptRoot\Kit.cs"
if ($LASTEXITCODE) { throw 'Kit build failed' }
& $compiler /nologo /warnaserror+ /platform:x64 /target:winexe /optimize+ /define:STABILITY "/out:$stage\StabilityCheck.exe" "/win32icon:$root\desktop\src-tauri\icons\icon.ico" "$PSScriptRoot\Kit.cs"
if ($LASTEXITCODE) { throw 'Stability check build failed' }
foreach ($image in 'VRAMShift.exe','vramshiftctl.exe','HardwareCheck.exe','StabilityCheck.exe','build\vramshift-policy.exe','build\nvsb-apps.dll') {
    Protect-ReleaseBinary "$stage\$image"
}
& python -B "$PSScriptRoot\manifest.py" $stage $Revision
if ($LASTEXITCODE) { throw 'Manifest generation failed' }
$digest = (Get-FileHash -LiteralPath "$stage\manifest.json").Hash.ToLower()
$code = 'internal static class Identity { public const string Hash = "' + $digest + '"; }'
Set-Content -LiteralPath "$native\Identity.cs" -Value $code -Encoding ASCII
& $compiler /nologo /warnaserror+ /target:winexe /platform:x64 /reference:System.Web.Extensions.dll /reference:Microsoft.CSharp.dll "/out:$stage\Setup.exe" "/win32icon:$root\desktop\src-tauri\icons\icon.ico" "$PSScriptRoot\Setup.cs" "$native\Identity.cs"
if ($LASTEXITCODE) { throw 'Installer build failed' }
Protect-ReleaseBinary "$stage\Setup.exe"
$test = Start-Process -FilePath "$stage\Setup.exe" -ArgumentList '--test' -PassThru -WindowStyle Hidden -Wait
if ($test.ExitCode) { throw 'Isolated install and uninstall failed' }
& "$stage\vramshiftctl.exe" check
if ($LASTEXITCODE) { throw 'Offline checks failed' }
& python -B "$PSScriptRoot\controller_smoke.py" $stage
if ($LASTEXITCODE) { throw 'Standalone launcher test failed' }
& python -B "$PSScriptRoot\gate_smoke.py" $stage
if ($LASTEXITCODE) { throw 'Simulated handoff test failed' }
& python -B "$PSScriptRoot\agent_smoke.py" $stage
if ($LASTEXITCODE) { throw 'Headless launcher test failed' }
& python -B "$PSScriptRoot\recovery_smoke.py" $stage
if ($LASTEXITCODE) { throw 'Supervisor recovery test failed' }
$originalData = $env:LOCALAPPDATA
try {
    $env:LOCALAPPDATA = Join-Path $native ('clean-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $env:LOCALAPPDATA | Out-Null
    $smoke = Start-Process -FilePath "$stage\VRAMShift.exe" -ArgumentList '--check-controller' -PassThru -WindowStyle Hidden -Wait
    if ($smoke.ExitCode) { throw "Desktop controller failed ($($smoke.ExitCode))" }
} finally { $env:LOCALAPPDATA = $originalData }
$package = Join-Path $Work 'vramshift-windows-x64.zip'
& python -B "$PSScriptRoot\archive.py" $stage $package
if ($LASTEXITCODE) { throw 'Portable archive verification failed' }
function Write-ReleaseDigest([string]$File) {
    $digest = (Get-FileHash -LiteralPath $File).Hash.ToLowerInvariant()
    $name = Split-Path -Leaf $File
    [IO.File]::WriteAllText("$File.sha256", "$digest  $name`n", [Text.Encoding]::ASCII)
}
Write-ReleaseDigest $package
$bundle = Join-Path $Work 'VRAMShift-Setup-x64.exe'
& $compiler /nologo /warnaserror+ /target:winexe /platform:x64 /optimize+ /define:BUNDLED /reference:System.Web.Extensions.dll /reference:System.IO.Compression.dll /reference:Microsoft.CSharp.dll "/resource:$package,portable.zip" "/out:$bundle" "/win32icon:$root\desktop\src-tauri\icons\icon.ico" "$PSScriptRoot\Setup.cs" "$native\Identity.cs"
if ($LASTEXITCODE) { throw 'Self-contained installer build failed' }
Protect-ReleaseBinary $bundle
$test = Start-Process -FilePath $bundle -ArgumentList '--test' -PassThru -WindowStyle Hidden -Wait
if ($test.ExitCode) { throw 'Bundled installer test failed' }
Write-ReleaseDigest $bundle
Write-Output $stage
