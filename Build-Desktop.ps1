param([switch]$RefreshRuntimes)
$ErrorActionPreference = 'Stop'
$source = $PSScriptRoot
$running = @(Get-Process -Name 'IELTS Speak King' -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq (Join-Path $source 'IELTS Speak King.exe') })
if ($running.Count) { throw 'Close IELTS Speak King before replacing its executable.' }

$build = New-Item -Path (Join-Path $source '.build') -ItemType Directory -Force
$launcher = Join-Path $build.FullName 'launcher.exe'
& (Join-Path $source 'desktop\build-launcher.ps1') -OutFile $launcher
$python = $env:SPEAK_KING_BUILD_PYTHON
if (!$python) { $python = Join-Path $source 'App Files\runtime\core\python.exe' }
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Set SPEAK_KING_BUILD_PYTHON to an x64 Windows Python 3.12 installation with filelock.'
}
$flags = @()
if ($RefreshRuntimes) { $flags += '--refresh-runtimes' }
& $python -B -u (Join-Path $source 'build_windows.py') --launcher $launcher @flags
if ($LASTEXITCODE -ne 0) { throw "Desktop build exited with code $LASTEXITCODE." }
