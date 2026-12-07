# Tests and builds dist\DriveIndex-v<VERSION>.exe, then points the shortcut at it.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$version = [regex]::Match((Get-Content 'Drive Index.pyw' -Raw), '(?m)^VERSION = "([\d.]+)"').Groups[1].Value
if (-not $version) { throw 'VERSION not found in Drive Index.pyw' }
$name = "DriveIndex-v$version"
$exe = Join-Path $PSScriptRoot "dist\$name.exe"
if (Test-Path $exe) { throw "$name.exe already exists. Raise VERSION in Drive Index.pyw first." }

# Python tools log to stderr, which must not count as a failure here.
$ErrorActionPreference = 'Continue'
python test_catalog.py
if ($LASTEXITCODE) { throw 'Tests failed, nothing built.' }
# Full paths: PyInstaller reads --icon and --add-data relative to the spec folder.
python -m PyInstaller --onefile --windowed --noconfirm --log-level WARN --name $name --specpath build `
    --icon "$PSScriptRoot\icon.ico" --add-data "$PSScriptRoot\icon.ico;." `
    --add-data "$PSScriptRoot\fonts;fonts" 'Drive Index.pyw'
if ($LASTEXITCODE -or -not (Test-Path $exe)) { throw 'Build failed.' }
$ErrorActionPreference = 'Stop'

$link = (New-Object -ComObject WScript.Shell).CreateShortcut("$PSScriptRoot\Drive Index.lnk")
$link.TargetPath = $exe
$link.Arguments = ''
$link.WorkingDirectory = "$PSScriptRoot\dist"
$link.Save()
"Built dist\$name.exe"
