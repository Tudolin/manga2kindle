# Baixa as ferramentas externas para .\tools (Windows).
# Uso: powershell -ExecutionPolicy Bypass -File scripts\setup_tools.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$tools = Join-Path $root "tools"
New-Item -ItemType Directory -Force -Path $tools | Out-Null

# 1) Real-ESRGAN ncnn Vulkan (upscale na GPU) — já vem com os modelos anime
$esrgan = Join-Path $tools "realesrgan"
if (-not (Test-Path "$esrgan\realesrgan-ncnn-vulkan.exe")) {
    Write-Host "Baixando Real-ESRGAN ncnn Vulkan..."
    $zip = Join-Path $tools "realesrgan.zip"
    Invoke-WebRequest "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip" -OutFile $zip
    Expand-Archive $zip -DestinationPath $esrgan -Force
    Remove-Item $zip
}

# 2) KCC (versão de linha de comando, kcc_c2e)
$kccDir = Join-Path $tools "kcc"
New-Item -ItemType Directory -Force -Path $kccDir | Out-Null
if (-not (Get-ChildItem $kccDir -Filter "*c2e*.exe" -ErrorAction SilentlyContinue)) {
    Write-Host "Baixando KCC (c2e) do último release..."
    $rel = Invoke-RestMethod "https://api.github.com/repos/ciromattia/kcc/releases/latest"
    $asset = $rel.assets | Where-Object { $_.name -match "c2e" -and $_.name -match "\.exe$" } | Select-Object -First 1
    if ($null -eq $asset) {
        Write-Warning "Não achei o executável c2e no release $($rel.tag_name). Instale com: pip install git+https://github.com/ciromattia/kcc"
    } else {
        Invoke-WebRequest $asset.browser_download_url -OutFile (Join-Path $kccDir $asset.name)
        Write-Host "KCC: $($asset.name) — coloque este caminho em kcc.binary no config.yaml"
    }
}

Write-Host "`nPronto. Confira os perfis com: tools\kcc\<exe> --help  (procure KPW6)"
