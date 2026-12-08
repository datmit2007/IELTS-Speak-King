param([Alias('OutputPath')][string]$OutFile = (Join-Path $PSScriptRoot '.build\launcher.exe'))

$ErrorActionPreference = 'Stop'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $csc)) { throw 'The x64 .NET Framework C# compiler was not found.' }

$build = Join-Path $PSScriptRoot '.build'
New-Item -ItemType Directory -Path $build -Force | Out-Null
$version = '1.0.4370.26'
$package = Join-Path $build "webview2-$version.nupkg"
$sha256 = '1C0DACAC84B70109B3FD42F90C53A0BA942ABC3A87590D7A4E0CCD86E4A06CF4'
if (!(Test-Path -LiteralPath $package) -or (Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash -ne $sha256) {
    $url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $package -TimeoutSec 90
}
if ((Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash -ne $sha256) {
    throw 'WebView2 SDK package checksum mismatch.'
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
$sdk = @(
    'lib/net462/Microsoft.Web.WebView2.Core.dll',
    'lib/net462/Microsoft.Web.WebView2.WinForms.dll',
    'runtimes/win-x64/native/WebView2Loader.dll'
)
$source = [IO.Compression.ZipFile]::OpenRead($package)
try {
    foreach ($entry in $sdk) {
        $file = Join-Path $build ($entry.Split('/')[-1])
        [IO.Compression.ZipFileExtensions]::ExtractToFile($source.GetEntry($entry), $file, $true)
    }
} finally {
    $source.Dispose()
}
$target = [IO.Path]::GetFullPath($OutFile)
[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target)) | Out-Null
$args = @('/nologo', '/langversion:5', '/platform:x64', '/target:winexe', '/optimize+', "/out:$target",
    "/win32manifest:$(Join-Path $PSScriptRoot 'app.manifest')",
    '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll', '/reference:System.Web.Extensions.dll')
foreach ($entry in $sdk) {
    $name = $entry.Split('/')[-1]
    $file = Join-Path $build $name
    if ($name -ne 'WebView2Loader.dll') { $args += "/reference:$file", "/resource:$file,$name" }
}
$icon = Join-Path (Split-Path -Parent $PSScriptRoot) 'app\SpeakKing.ico'
$args += "/win32icon:$icon"
$args += (Get-ChildItem -LiteralPath $PSScriptRoot -File -Filter '*.cs' | Select-Object -ExpandProperty FullName)
& $csc @args
if ($LASTEXITCODE -ne 0) { throw 'The desktop launcher failed to build.' }
$target
