param(
    [string]$ExePath = (Join-Path $PSScriptRoot 'dist\ComptaSimple\ComptaSimple.exe')
)

$ErrorActionPreference = 'Stop'

$subject = 'CN=Association Musulmane Dauphinoise'
$friendlyName = 'ComptaSimple Code Signing'

if (-not (Test-Path -LiteralPath $ExePath)) {
    throw "Executable introuvable : $ExePath"
}

$certificate = Get-ChildItem -Path Cert:\CurrentUser\My -CodeSigningCert |
    Where-Object { $_.Subject -eq $subject -and $_.NotAfter -gt (Get-Date) } |
    Sort-Object NotAfter -Descending |
    Select-Object -First 1

if ($null -eq $certificate) {
    $certificate = New-SelfSignedCertificate `
        -Type CodeSigningCert `
        -Subject $subject `
        -FriendlyName $friendlyName `
        -KeyAlgorithm RSA `
        -KeyLength 2048 `
        -HashAlgorithm SHA256 `
        -KeyUsage DigitalSignature `
        -CertStoreLocation Cert:\CurrentUser\My `
        -NotAfter (Get-Date).AddYears(3)

    Write-Output "Certificat local cree : $($certificate.Thumbprint)"
}

$rootCertificate = Get-ChildItem -Path Cert:\CurrentUser\Root |
    Where-Object { $_.Thumbprint -eq $certificate.Thumbprint }

if ($null -eq $rootCertificate) {
    $certificatePath = Join-Path $env:TEMP 'ComptaSimple-CodeSigning.cer'
    try {
        Export-Certificate -Cert $certificate -FilePath $certificatePath -Force | Out-Null
        Import-Certificate -FilePath $certificatePath -CertStoreLocation Cert:\CurrentUser\Root | Out-Null
    }
    finally {
        Remove-Item -LiteralPath $certificatePath -Force -ErrorAction SilentlyContinue
    }
}

$signature = Set-AuthenticodeSignature `
    -FilePath $ExePath `
    -Certificate $certificate `
    -HashAlgorithm SHA256

if ($signature.Status -ne 'Valid') {
    throw "La signature numerique a echoue : $($signature.Status) - $($signature.StatusMessage)"
}

Write-Output "Executable signe : $ExePath"
Write-Output "Certificat : $($certificate.Subject) ($($certificate.Thumbprint))"
