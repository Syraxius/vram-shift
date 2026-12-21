param([switch]$Preview, [switch]$Portable)

$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    $sources = @('tray\Launcher.cs', 'tray\Controls.cs', 'tray\Tray.cs', 'tray\Activity.cs', 'tray\Policy.g.cs', 'build\Installation.g.cs')
    $options = @('/nologo', '/warnaserror+', '/platform:x64', '/optimize+', '/reference:System.Web.Extensions.dll',
        '/resource:desktop\src-tauri\icons\icon.png,VRAMShift.png', '/win32icon:desktop\src-tauri\icons\icon.ico')
    New-Item -ItemType Directory -Path 'build' -Force | Out-Null
    $controller = (Resolve-Path -LiteralPath '.\experiment\model_session.py').ProviderPath
    $code = 'internal static class Installation { internal const string Controller = @"' + $controller + '"; }'
    if ($Portable) {
        $code = 'internal static class Installation { internal static readonly string Controller = System.IO.Path.Combine(System.AppDomain.CurrentDomain.BaseDirectory, @"experiment\model_session.py"); }'
    }
    Set-Content -LiteralPath 'build\Installation.g.cs' -Value $code -Encoding UTF8
    & $compiler @options /target:exe /main:VRAMShift.Tests /out:build\TrayTests.exe @sources tray\Tests.cs
    if ($LASTEXITCODE -ne 0) { throw 'Tray test compilation failed.' }
    & $compiler @options /target:winexe /out:build\VRAMShift.exe @sources
    if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed.' }
    $testOptions = @()
    if ($Preview) { $testOptions += '--preview' }
    & .\build\TrayTests.exe @testOptions
    if ($LASTEXITCODE -ne 0) { throw 'Launcher tests failed.' }
} finally {
    Pop-Location
}
