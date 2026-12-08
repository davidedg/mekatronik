# Build the Windows package: dist\windows\mekatronik (PyInstaller) and, with Inno Setup,
# dist\windows\mekatronik-<version>-setup.exe. Run from anywhere:
#     powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1 [-Python <python.exe>] [-NoInstaller]
#                                                                         [-Iscc <ISCC.exe>] [-Root <tree>]
# Needs Python 3.11 or later (3.12 or later for the current PySide6) and, for the installer, Inno Setup
# (-Iscc, else ISCC.exe on the PATH or in its default folder). Everything else is installed into
# build\windows\venv, in the versions of constraints.txt (next to this script).
# -Root: the source tree to build (its src, mekatronik.spec and mekatronik.iss), when it is not the one this
# script is in (the release workflow builds a tag with the scripts of its own commit).
param([string]$Python = "python", [switch]$NoInstaller, [string]$Iscc = "", [string]$Root = "")
$ErrorActionPreference = "Stop"
$root = (Resolve-Path $(if ($Root) { $Root } else { Join-Path $PSScriptRoot "..\.." })).Path
$recipes = Join-Path $root "packaging\windows"
$env:PIP_CONSTRAINT = Join-Path $PSScriptRoot "constraints.txt"     # also for the build of the package itself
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
# PyInstaller looks for libraries along the PATH too: with Windows' own folders alone, what other
# programs of this machine keep there stays out of the package
$path = $env:PATH
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
try {
    Run $py @("-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", $dist, "--workpath", (Join-Path $work "work"),
              (Join-Path $recipes "mekatronik.spec"))
} finally { $env:PATH = $path }
$version = & $py -c "import importlib.metadata as m; print(m.version('mekatronik'))"
Write-Host "built $dist\mekatronik ($version)"
if ($NoInstaller) { exit 0 }

$iscc = $Iscc
if (-not $iscc) { $iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source }
if (-not $iscc) {
    $iscc = Get-ChildItem "$env:ProgramFiles\Inno Setup*\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup*\ISCC.exe",
                          "$env:LOCALAPPDATA\Programs\Inno Setup*\ISCC.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $iscc) { throw "Inno Setup (ISCC.exe) not found: install it, or pass -NoInstaller" }
Run $iscc @("/Qp", "/DVersion=$version", (Join-Path $recipes "mekatronik.iss"))
Write-Host "built $dist\mekatronik-$version-setup.exe"
