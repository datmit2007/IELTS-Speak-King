param([int]$Port = 8765, [switch]$NoOpen)
$ErrorActionPreference = 'Stop'
$appFolder = $PSScriptRoot
$running = @(Get-Process -Name 'IELTS Speak King' -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq (Join-Path $appFolder 'IELTS Speak King.exe') })
if ($running.Count) { throw 'Close the desktop app before using its library in development.' }
$env:SPEAK_KING_HOME = (Get-Item -LiteralPath $appFolder).FullName
$runtime = Join-Path $appFolder 'App Files\runtime'
$python = Join-Path $runtime 'core\python.exe'
if (Test-Path -LiteralPath $python -PathType Leaf) {
    $env:SPEAK_KING_RUNTIME = $runtime
} else {
    $python = $env:SPEAK_KING_BUILD_PYTHON
    if (!$python) { throw 'Install the core runtime or set SPEAK_KING_BUILD_PYTHON to an existing Python executable.' }
}
$flags = @()
if ($NoOpen) { $flags += '--no-open' }
& $python -B (Join-Path $PSScriptRoot 'app\server.py') --port $Port @flags
exit $LASTEXITCODE
