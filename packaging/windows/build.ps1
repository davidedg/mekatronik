# Build the Windows package: dist\windows\mekatronik (PyInstaller) and, with Inno Setup,
# dist\windows\mekatronik-<version>-setup.exe. Run from anywhere:
#     powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1 [-Python <python.exe>] [-NoInstaller]
# Needs Python 3.11 or later (3.12 or later for the current PySide6) and, for the installer, Inno Setup
# (ISCC.exe on the PATH or in its default folder). Everything else is installed into build\windows\venv.
param([string]$Python = "python", [switch]$NoInstaller)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$work = Join-Path $root "build\windows"
$dist = Join-Path $root "dist\windows"
$venv = Join-Path $work "venv"
$py = Join-Path $venv "Scripts\python.exe"

function Run([string]$exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "$exe $arguments failed ($LASTEXITCODE)" }
}

if (-not (Test-Path $py)) { Run $Python @("-m", "venv", $venv) }
Run $py @("-m", "pip", "install", "--quiet", "--upgrade", "pip")
# not editable: the package is built from a copy, with its metadata
Run $py @("-m", "pip", "install", "--quiet", "--upgrade", "--force-reinstall", "--no-deps", $root)
Run $py @("-m", "pip", "install", "--quiet", "$root[agent,gui]", "pyinstaller")
Run $py @("-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", $dist, "--workpath", (Join-Path $work "work"),
          (Join-Path $PSScriptRoot "mekatronik.spec"))
$version = & $py -c "import importlib.metadata as m; print(m.version('mekatronik'))"
Write-Host "built $dist\mekatronik ($version)"
if ($NoInstaller) { exit 0 }

$iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
if (-not $iscc) {
    $iscc = Get-ChildItem "$env:ProgramFiles\Inno Setup*\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup*\ISCC.exe",
                          "$env:LOCALAPPDATA\Programs\Inno Setup*\ISCC.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $iscc) { throw "Inno Setup (ISCC.exe) not found: install it, or pass -NoInstaller" }
Run $iscc @("/Qp", "/DVersion=$version", (Join-Path $PSScriptRoot "mekatronik.iss"))
Write-Host "built $dist\mekatronik-$version-setup.exe"
