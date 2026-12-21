param(
    [Parameter(Mandatory = $true)]
    [string]$Payload
)

$ErrorActionPreference = 'Stop'

$installDirectory = Join-Path $env:LOCALAPPDATA 'Programs\ComptaSimpleAssociation'
$dataDirectory = Join-Path $env:LOCALAPPDATA 'AssociationMusulmaneDauphinoise\ComptaSimpleAssociation\Data'
$stagingDirectory = Join-Path $env:TEMP "ComptaPostgreSQL-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Path $dataDirectory -Force | Out-Null
New-Item -ItemType Directory -Path $stagingDirectory -Force | Out-Null

try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($Payload, $stagingDirectory)

    New-Item -ItemType Directory -Path $installDirectory -Force | Out-Null
    Get-ChildItem -LiteralPath $stagingDirectory -Force |
        ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $installDirectory -Recurse -Force }
}
finally {
    if (Test-Path -LiteralPath $stagingDirectory) {
        Remove-Item -LiteralPath $stagingDirectory -Recurse -Force
    }
}

$shortcutDirectory = Join-Path $env:USERPROFILE 'Desktop'
$shortcutPath = Join-Path $shortcutDirectory 'Comptabilite Association.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = Join-Path $installDirectory 'Lancer_Compta.bat'
$shortcut.WorkingDirectory = $installDirectory
$shortcut.Description = 'Comptabilite Association Musulmane Dauphinoise'
$shortcut.Save()

Start-Process -FilePath $shortcut.TargetPath -WorkingDirectory $installDirectory
