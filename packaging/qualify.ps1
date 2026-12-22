# Development hosts with the local pinned model fixtures only.
# Freeze sources and native assets outside the upgrade and installation directories.
param(
    [Parameter(Mandatory=$true)][string]$Stage,
    [Parameter(Mandatory=$true)][string]$Python,
    [ValidateSet('Prepare','Three','Matrix','MixedProbe','MixedDay')][string]$Action = 'Prepare',
    [string]$Resume = '',
    [ValidateRange(0,24)][double]$WanReserveGiB = 8.5,
    [ValidateSet('0','auto')][string]$Pins = '0',
    [ValidateRange(1,100)][int]$Repeat = 10
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$Stage = (Resolve-Path -LiteralPath $Stage).ProviderPath
$Python = (Resolve-Path -LiteralPath $Python).ProviderPath
$work = Join-Path $env:LOCALAPPDATA 'VRAMShift-Dev'
$profileDir = Join-Path $env:LOCALAPPDATA 'NVSwitchboard'
if (!(Test-Path -LiteralPath $profileDir)) { $profileDir = Join-Path $env:LOCALAPPDATA 'VRAMShift' }
if ($Resume) {
    if ($Action -ne 'Matrix' -or $Resume -cnotmatch '^[a-f0-9]{32}$') { throw 'Expected a matrix run ID' }
    $run = Join-Path $profileDir "lab\$Resume"
    $id = (Get-Content -LiteralPath "$run\runner.txt" -Raw).Trim()
    if ($id -cnotmatch '^[a-f0-9]{32}$') { throw 'Invalid runner ID' }
} else {
    $id = [guid]::NewGuid().ToString('N')
}
$folder = Join-Path $work "qualify-$id"
if ($Resume -and !(Test-Path -LiteralPath $folder)) {
    $folder = Join-Path $env:LOCALAPPDATA "NVSB-Dev\qualify-$id"
}
$manifest = Get-Content -LiteralPath "$Stage\manifest.json" -Raw | ConvertFrom-Json
$digest = (Get-FileHash -LiteralPath "$Stage\manifest.json").Hash.ToLowerInvariant()
foreach ($entry in $manifest.files.PSObject.Properties) {
    if ((Get-FileHash -LiteralPath (Join-Path $Stage $entry.Name)).Hash -ne $entry.Value) {
        throw "Damaged candidate component $($entry.Name)"
    }
}
if (!$Resume) {
    foreach ($dir in $folder,"$folder\experiment","$folder\build") {
        New-Item -ItemType Directory -Path $dir | Out-Null
    }
    Get-ChildItem -LiteralPath "$root\experiment" -File -Filter '*.py' |
        Copy-Item -Destination "$folder\experiment"
    Get-ChildItem -LiteralPath "$Stage\experiment" -File -Filter '*.py' |
        Copy-Item -Destination "$folder\experiment" -Force
    New-Item -ItemType Directory -Path "$folder\tray" | Out-Null
    Copy-Item -LiteralPath "$root\tray\default-apps.json" -Destination "$folder\tray"
    @{revision=$manifest.revision; manifest_sha256=$digest} | ConvertTo-Json |
        Set-Content -LiteralPath "$folder\candidate.json" -Encoding ASCII
    Copy-Item -LiteralPath "$root\workflows","$root\evidence" -Recurse -Destination $folder
    Copy-Item -LiteralPath "$Stage\build\vramshift-policy.exe","$Stage\build\nvsb-apps.dll" -Destination "$folder\build"
}
if ($Resume) {
    $plan = Get-Content -LiteralPath "$run\plan.json" -Raw | ConvertFrom-Json
    if ($plan.candidate -and $plan.candidate.manifest_sha256 -ne $digest) { throw 'Package changed' }
    $WanReserveGiB = $plan.wan_reserve
    $Pins = if ($null -eq $plan.pins) { 'auto' } else { [string]$plan.pins }
    $Repeat = $plan.repeats
}
$reserve = $WanReserveGiB.ToString([Globalization.CultureInfo]::InvariantCulture)
$policy = if ($Resume -and !$manifest.files.'build/vramshift-policy.exe') { 'nvsb.exe' } else { 'vramshift-policy.exe' }
foreach ($name in $policy,'nvsb-apps.dll') {
    $hash = (Get-FileHash -LiteralPath "$folder\build\$name").Hash
    if ($hash -ne $manifest.files."build/$name") { throw "Package mismatch for $name" }
}
if ($Action -eq 'Prepare') { Write-Output $folder; exit 0 }
$options = @('-B','-u')
$env:NVSB_LAB_SAVE = '1'
Remove-Item -LiteralPath Env:NVSB_LAB_DELTA -ErrorAction SilentlyContinue
if ($Action -in 'MixedProbe','MixedDay') {
    Remove-Item -LiteralPath Env:NVSB_LAB_SAVE -ErrorAction SilentlyContinue
    $options += @('experiment\windows_soak.py','--execute','--package', ('"' + $Stage + '"'))
    if ($Action -eq 'MixedDay') { $options += '--day' }
} elseif ($Action -eq 'Three') {
    $options += @('experiment\three_way.py','--execute','--reserve-vram',$reserve)
} else {
    $options += @('experiment\matrix.py','--execute','--parallel-save','--pins',$Pins,
                  '--wan-reserve',$reserve,'--repeat',"$Repeat")
    if ($Resume) { $options += @('--resume',$Resume) }
}
$attempt = [guid]::NewGuid().ToString('N')
$worker = Start-Process -FilePath $Python -WorkingDirectory $folder -ArgumentList $options -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput "$folder\$attempt.log" -RedirectStandardError "$folder\$attempt.err"
Write-Output "PID $($worker.Id)  $folder  $attempt"
