$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$distDirectory = Join-Path $projectRoot 'dist'
$stageDirectory = Join-Path $distDirectory '_postgresql_stage'
$payloadDirectory = Join-Path $stageDirectory 'payload'
$pythonDirectory = Join-Path $payloadDirectory 'python'
$appDirectory = Join-Path $payloadDirectory 'app'
$installerDirectory = Join-Path $stageDirectory 'installer'
$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
$iexpress = Join-Path $env:WINDIR 'System32\iexpress.exe'

if (-not (Test-Path -LiteralPath $venvPython)) {
    throw "Python du projet introuvable : $venvPython"
}
if (-not (Test-Path -LiteralPath $iexpress)) {
    throw "IExpress est introuvable : $iexpress"
}

$basePrefix = (& $venvPython -c 'import sys; print(sys.base_prefix)').Trim()
if ($LASTEXITCODE -ne 0) {
    throw 'Impossible de déterminer le runtime Python du venv.'
}
$sitePackages = Join-Path $projectRoot '.venv\Lib\site-packages'
if (-not (Test-Path -LiteralPath (Join-Path $sitePackages 'django'))) {
    throw "Django est introuvable dans le venv : $sitePackages"
}

if (Test-Path -LiteralPath $stageDirectory) {
    Remove-Item -LiteralPath $stageDirectory -Recurse -Force
}
New-Item -ItemType Directory -Path $pythonDirectory, $appDirectory, $installerDirectory -Force | Out-Null
New-Item -ItemType Directory -Path $distDirectory -Force | Out-Null

foreach ($file in @('python.exe', 'python3.dll', 'python311.dll', 'pythonw.exe', 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt')) {
    $source = Join-Path $basePrefix $file
    if (-not (Test-Path -LiteralPath $source)) {
        throw "Fichier runtime Python manquant : $source"
    }
    Copy-Item -LiteralPath $source -Destination $pythonDirectory
}

foreach ($directory in @('DLLs', 'Lib')) {
    $source = Join-Path $basePrefix $directory
    $destination = Join-Path $pythonDirectory $directory
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    if ($directory -eq 'Lib') {
        Get-ChildItem -LiteralPath $source -Force |
            Where-Object { $_.Name -ne 'site-packages' } |
            ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $destination -Recurse -Force }
    }
    else {
        Copy-Item -Path (Join-Path $source '*') -Destination $destination -Recurse -Force
    }
}

$siteDestination = Join-Path $pythonDirectory 'Lib\site-packages'
New-Item -ItemType Directory -Path $siteDestination -Force | Out-Null
& robocopy.exe $sitePackages $siteDestination /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP
if ($LASTEXITCODE -ge 8) {
    throw "La copie des dépendances Python a échoué (robocopy $LASTEXITCODE)."
}

@'
python311.zip
.
DLLs
Lib
Lib\site-packages
..\app
import site
'@ | Set-Content -LiteralPath (Join-Path $pythonDirectory 'python311._pth') -Encoding Ascii

foreach ($item in @('compta', 'core', 'templates')) {
    Copy-Item -LiteralPath (Join-Path $projectRoot $item) -Destination $appDirectory -Recurse -Force
}
Copy-Item -LiteralPath (Join-Path $projectRoot 'manage.py') -Destination $appDirectory
Copy-Item -LiteralPath (Join-Path $projectRoot 'desktop_launcher.py') -Destination $appDirectory
Copy-Item -LiteralPath (Join-Path $projectRoot 'migrer_sqlite_vers_postgres.py') -Destination $appDirectory
Copy-Item -LiteralPath (Join-Path $projectRoot 'Lancer_Compta.bat') -Destination $payloadDirectory
Copy-Item -LiteralPath (Join-Path $projectRoot 'installer\README.txt') -Destination $payloadDirectory

$payloadZip = Join-Path $installerDirectory 'ComptaPostgreSQL.zip'
Compress-Archive -Path (Join-Path $payloadDirectory '*') -DestinationPath $payloadZip -CompressionLevel Optimal
Copy-Item -LiteralPath (Join-Path $projectRoot 'installer\install.cmd') -Destination $installerDirectory
Copy-Item -LiteralPath (Join-Path $projectRoot 'installer\install.ps1') -Destination $installerDirectory

$setupPath = Join-Path $distDirectory 'Compta-PostgreSQL-Setup.exe'
$sedPath = Join-Path $installerDirectory 'Compta-PostgreSQL-Setup.sed'
$generatedFiles = @(
    $setupPath,
    (Join-Path $distDirectory '~Compta-PostgreSQL-Setup.CAB'),
    (Join-Path $distDirectory '~Compta-PostgreSQL-Setup.DDF'),
    (Join-Path $distDirectory '~Compta-PostgreSQL-Setup_LAYOUT.INF'),
    (Join-Path $distDirectory '~Compta-PostgreSQL-Setup.RPT')
)
foreach ($file in $generatedFiles) {
    if (Test-Path -LiteralPath $file) {
        Remove-Item -LiteralPath $file -Force
    }
}
$sourceRoot = $installerDirectory.TrimEnd('\') + '\'
$sed = @"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ExtractOnly=0
ShowInstallProgramWindow=1
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=%InstallPrompt%
DisplayLicense=%DisplayLicense%
FinishMessage=%FinishMessage%
TargetName=%TargetName%
FriendlyName=%FriendlyName%
AppLaunched=%AppLaunched%
PostInstallCmd=%PostInstallCmd%
AdminQuietInstCmd=%AdminQuietInstCmd%
UserQuietInstCmd=%UserQuietInstCmd%
SourceFiles=SourceFiles
Strings=Strings
[Strings]
FILE0="ComptaPostgreSQL.zip"
FILE1="install.cmd"
FILE2="install.ps1"
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName=$setupPath
FriendlyName=Comptabilite Association PostgreSQL
AppLaunched=cmd.exe /c install.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
[SourceFiles]
SourceFiles0=$sourceRoot
[SourceFiles0]
%FILE0%=
%FILE1%=
%FILE2%=
"@
Set-Content -LiteralPath $sedPath -Value $sed -Encoding Default

$iexpressProcess = Start-Process -FilePath $iexpress -ArgumentList @('/N', $sedPath) -Wait -PassThru
if ($iexpressProcess.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $setupPath)) {
    throw 'La création de Compta-PostgreSQL-Setup.exe a échoué.'
}

Remove-Item -LiteralPath $stageDirectory -Recurse -Force
foreach ($file in $generatedFiles | Select-Object -Skip 1) {
    if (Test-Path -LiteralPath $file) {
        Remove-Item -LiteralPath $file -Force
    }
}
Write-Output "Installateur PostgreSQL créé : $setupPath"
