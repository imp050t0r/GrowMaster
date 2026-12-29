# Ustvari stalen ključ za podpis aplikacije Android in ga shrani v GitHub Secrets.
# Ključ in geslo ostaneta pri tebi. Skripta obstoječega ključa nikoli ne prepiše.
param(
    [string]$Repo = "imp050t0r/GrowMaster",
    [string]$Folder = (Join-Path ([Environment]::GetFolderPath("MyDocuments")) "GrowMaster-Android-kljuc")
)
$ErrorActionPreference = "Stop"

function Assert-Ok([string]$Message) { if ($LASTEXITCODE -ne 0) { throw $Message } }
function Read-Secret([string]$Prompt) {
    [Net.NetworkCredential]::new("", (Read-Host $Prompt -AsSecureString)).Password
}

# Git za Windows vsebuje openssl, vendar ga običajno ne doda v PATH.
$git = Get-Command git -ErrorAction SilentlyContinue
if ($git -and -not (Get-Command openssl -ErrorAction SilentlyContinue)) {
    $bundled = Join-Path (Split-Path (Split-Path $git.Source)) "usr\bin\openssl.exe"
    if (Test-Path $bundled) { Set-Alias openssl $bundled }
}
foreach ($tool in "openssl", "gh") {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "Manjka program $tool." }
}
$keystore = Join-Path $Folder "growmaster-android.p12"
$exists = Test-Path $keystore
if ($exists) { Write-Host "Ključ že obstaja: $keystore. Uporabim ga in ga ne spremenim." }

$password = Read-Secret "Geslo za ključ (najmanj 12 znakov: črke brez šumnikov, številke, - in _)"
if ($password -cnotmatch '^[A-Za-z0-9_-]{12,}$') { throw "Geslo mora imeti najmanj 12 znakov: črke brez šumnikov, številke, - in _." }
if (-not $exists -and $password -cne (Read-Secret "Ponovi geslo")) { throw "Gesli se ne ujemata." }

$env:GM_KEY_PASSWORD = $password
$private = Join-Path $Folder "zacasno.pem"
$certificate = Join-Path $Folder "zacasno.crt"
try {
    if (-not $exists) {
        New-Item -ItemType Directory -Force $Folder | Out-Null
        openssl req -x509 -newkey rsa:4096 -days 10950 -subj "/CN=GrowMaster" -keyout $private -out $certificate -passout env:GM_KEY_PASSWORD
        Assert-Ok "Ključa ni bilo mogoče ustvariti."
        openssl pkcs12 -export -name growmaster -inkey $private -in $certificate -out $keystore -passin env:GM_KEY_PASSWORD -passout env:GM_KEY_PASSWORD
        if ($LASTEXITCODE -ne 0) { Remove-Item $keystore -ErrorAction SilentlyContinue; throw "Ključa ni bilo mogoče shraniti." }
    }
    openssl pkcs12 -in $keystore -passin env:GM_KEY_PASSWORD -noout
    Assert-Ok "Geslo ni pravilno za ta ključ."

    [Convert]::ToBase64String([IO.File]::ReadAllBytes($keystore)) | gh secret set ANDROID_KEYSTORE_BASE64 --repo $Repo
    Assert-Ok "Ključa ni bilo mogoče shraniti v GitHub. Zaženi skripto znova."
    $password | gh secret set ANDROID_KEYSTORE_PASSWORD --repo $Repo
    Assert-Ok "Gesla ni bilo mogoče shraniti v GitHub. Zaženi skripto znova."
} finally {
    Remove-Item Env:GM_KEY_PASSWORD
    Remove-Item $private, $certificate -ErrorAction SilentlyContinue
}
Write-Host "`nKončano. Ključ je v $keystore in v GitHub Secrets."
Write-Host "Geslo shrani v upravitelja gesel, datoteko pa kopiraj še na drugo varno mesto."
Write-Host "Brez njiju nameščenih aplikacij ne bo več mogoče posodobiti."
