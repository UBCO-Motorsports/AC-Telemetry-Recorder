param(
    [Parameter(Mandatory = $true)][string]$PythonRoot,
    [Parameter(Mandatory = $true)][string]$Output,
    [switch]$Direct
)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PythonRoot 'python.exe'
$version = & $python -c 'import struct,sys; print(f"{sys.version_info.major}.{sys.version_info.minor}-{struct.calcsize(chr(80))*8}")'
if ($version -ne '3.13-64') { throw "Use a 64-bit CPython 3.13 Windows installation." }
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$icon = Join-Path $PSScriptRoot 'michigan-logo.ico'
$outputPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
$parent = [IO.Path]::GetDirectoryName($outputPath)
[IO.Directory]::CreateDirectory($parent) | Out-Null
$payload = Join-Path $parent ('mi18-build-' + [guid]::NewGuid().ToString('N') + '.zip')
try {
    $mode = if ($Direct) { 'direct' } else { 'legacy' }
    & $python (Join-Path $PSScriptRoot 'build_payload.py') $PythonRoot $payload $mode
    if ($LASTEXITCODE) { throw 'Could not build the Python payload.' }
    $compilerOptions = @(
        '/nologo', '/optimize+', '/target:winexe', '/platform:x64', "/out:$outputPath",
        "/win32icon:$icon",
        "/resource:$payload,michigan.zip", '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll',
        '/reference:System.Web.Extensions.dll', '/reference:System.IO.Compression.dll',
        '/reference:System.IO.Compression.FileSystem.dll', '/reference:Microsoft.CSharp.dll',
        (Join-Path $PSScriptRoot 'RecorderTheme.cs'),
        (Join-Path $PSScriptRoot 'Setup.cs')
    )
    if ($Direct) {
        $compilerOptions += '/define:DIRECT_PILOT'
        $compilerOptions += "/resource:$(Join-Path $PSScriptRoot 'ubco-motorsports.png'),ubco-motorsports.png"
        $compilerOptions += (Join-Path $PSScriptRoot 'DirectWindow.cs')
        $compilerOptions += (Join-Path $PSScriptRoot 'RecorderFrame.cs')
        $compilerOptions += (Join-Path $PSScriptRoot 'RecordingHotkey.cs')
        $compilerOptions += (Join-Path $PSScriptRoot 'ControllerInput.cs')
        $compilerOptions += (Join-Path $PSScriptRoot 'FolderPicker.cs')
        $compilerOptions += (Join-Path $PSScriptRoot 'LiveTelemetry.cs')
        $compilerOptions += (Join-Path $PSScriptRoot 'GameOverlay.cs')
        $compilerOptions += (Join-Path $PSScriptRoot 'RunReview.cs')
    }
    & $compiler @compilerOptions
    if ($LASTEXITCODE) { throw 'Could not compile the installer.' }
    Get-FileHash -LiteralPath $outputPath -Algorithm SHA256
}
finally {
    if (Test-Path -LiteralPath $payload) { Remove-Item -LiteralPath $payload }
}
