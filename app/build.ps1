# Build the CodeMap app and its installer (Windows x64).
#
#   powershell -File app\build.ps1 [-Version 1.0.0] [-UpdateRepo owner/name] [-SkipInstaller]
#
# -UpdateRepo: the GitHub repo whose Releases the app checks for new versions (empty = no update check).
#
# Output: app\dist\CodeMap\ (the program folder) and app\dist\CodeMap-Setup-<version>.exe (the installer).
# Needs on the build machine: Python 3.11+, .NET SDK 10, internet the first time (pip packages, NuGet, Inno Setup).
# The people who install the app need none of these.
param(
    [string]$Version = "1.0.0",
    [string]$UpdateRepo = "",
    [switch]$SkipInstaller
)
$ErrorActionPreference = "Stop"
$App = $PSScriptRoot
$Skill = Join-Path (Split-Path $App -Parent) "iw-code-map"
$Build = Join-Path $App "build"
$Dist = Join-Path $App "dist"
$Venv = Join-Path $App ".venv"
$Py = Join-Path $Venv "Scripts\python.exe"

function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what thất bại (mã $LASTEXITCODE)" } }

if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "Version phải dạng 1.2.3" }

Step "1/5 Môi trường Python để đóng gói ($Venv)"
if (-not (Test-Path $Py)) {
    python -m venv $Venv; Check "Tạo venv"
}
& $Py -m pip install --disable-pip-version-check -q -r (Join-Path $App "requirements-build.txt"); Check "pip install"

Step "2/5 Bộ đọc C# (self-contained, không cần .NET trên máy người dùng)"
New-Item -ItemType Directory -Force $Build | Out-Null
dotnet publish (Join-Path $Skill "assets\indexer\CodeMapIndexer.csproj") -c Release -r win-x64 --self-contained true `
    -p:PublishSingleFile=true -p:EnableCompressionInSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true `
    -p:DebugType=none -nologo -v q --artifacts-path (Join-Path $Build "indexer-art") -o (Join-Path $Build "indexer")
Check "dotnet publish"

Step "3/5 Thông tin phiên bản $Version"
[IO.File]::WriteAllText((Join-Path $Build "version.txt"), $Version)
$repoJson = if ($UpdateRepo) { "{`"repo`": `"$UpdateRepo`"}" } else { '{"repo": null}' }
[IO.File]::WriteAllText((Join-Path $Build "update.json"), $repoJson)
$v = $Version.Split(".")
$fv = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($($v[0]), $($v[1]), $($v[2]), 0), prodvers=($($v[0]), $($v[1]), $($v[2]), 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('FileDescription', 'CodeMap - ban do code Unity'),
    StringStruct('ProductName', 'CodeMap'),
    StringStruct('FileVersion', '$Version'),
    StringStruct('ProductVersion', '$Version')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
"@
[IO.File]::WriteAllText((Join-Path $Build "file_version.txt"), $fv)

Step "4/5 Đóng gói app (PyInstaller)"
& $Py -m PyInstaller (Join-Path $App "codemap.spec") --noconfirm --clean --log-level WARN `
    --distpath $Dist --workpath (Join-Path $Build "pyinstaller")
Check "PyInstaller"
$cli = Join-Path $Dist "CodeMap\codemap-cli.exe"
& $cli home | Out-Null; Check "Chạy thử codemap-cli.exe"
Write-Host "Thư mục app: $(Join-Path $Dist 'CodeMap')"

if ($SkipInstaller) { return }
Step "5/5 Bộ cài (Inno Setup)"
$iscc = @(
    (Get-Command ISCC.exe -ErrorAction SilentlyContinue | ForEach-Object Source),
    (Join-Path $App ".tools\InnoSetup\ISCC.exe"),
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $iscc) {
    # not on this machine: install it next to this script only (no admin, nothing system-wide)
    $tools = Join-Path $App ".tools"
    New-Item -ItemType Directory -Force $tools | Out-Null
    $setup = Join-Path $tools "innosetup.exe"
    Write-Host "Tải Inno Setup vào $tools…"
    Invoke-WebRequest "https://jrsoftware.org/download.php/is.exe" -OutFile $setup -UseBasicParsing
    Start-Process $setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/NOICONS", `
        "/DIR=`"$(Join-Path $tools 'InnoSetup')`"" -Wait
    Remove-Item $setup -Force
    $iscc = Join-Path $tools "InnoSetup\ISCC.exe"
    if (-not (Test-Path $iscc)) { throw "Không cài được Inno Setup" }
}
Push-Location $App
try {
    & $iscc /Q "/DAppVersion=$Version" (Join-Path $App "installer.iss"); Check "Inno Setup"
} finally { Pop-Location }
Get-Item (Join-Path $Dist "CodeMap-Setup-$Version.exe") | ForEach-Object {
    Write-Host ("Bộ cài: {0} ({1:N0} MB)" -f $_.FullName, ($_.Length / 1MB)) -ForegroundColor Green
}
