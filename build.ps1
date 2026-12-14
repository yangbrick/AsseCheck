# Gera o AsseCheck.exe e copia para a pasta do projeto.
# Antes de substituir, guarda o .exe anterior em versoes\AsseCheck_vN\AsseCheck.exe.
# Uso:  powershell -ExecutionPolicy Bypass -File build.ps1
param([string]$Destino = $PSScriptRoot)
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

python -m pip install --quiet -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --console --name AsseCheck `
  --add-data "$PSScriptRoot\templates;templates" --add-data "$PSScriptRoot\static;static" `
  --distpath build\dist --workpath build\work --specpath build app.py
if ($LASTEXITCODE -ne 0) { throw "Falha no PyInstaller" }

$exe = Join-Path $Destino "AsseCheck.exe"
$rodando = Get-Process AsseCheck -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }
if ($rodando) {
  Write-Warning "AsseCheck.exe está em execução; feche-o para atualizar. Novo exe em build\dist\AsseCheck.exe"
  exit 1
}

if (Test-Path $exe) {
  $versoes = Join-Path $Destino "versoes"
  New-Item -ItemType Directory -Force $versoes | Out-Null
  $n = 0
  Get-ChildItem $versoes -Directory -Filter "AsseCheck_v*" | ForEach-Object {
    if ($_.Name -match '^AsseCheck_v(\d+)$' -and [int]$Matches[1] -gt $n) { $n = [int]$Matches[1] }
  }
  $pasta = Join-Path $versoes ("AsseCheck_v" + ($n + 1))
  New-Item -ItemType Directory -Force $pasta | Out-Null
  Copy-Item $exe $pasta -Force
  # junto vai o arquivo de novidades que acompanhava o exe anterior
  $novAntigo = Join-Path $Destino "AsseCheck - novidades.txt"
  if (Test-Path $novAntigo) { Copy-Item $novAntigo (Join-Path $pasta "novidades.txt") -Force }
  # cópia de segurança do banco antes de a versão nova atualizá-lo
  Get-ChildItem $Destino -Filter "assecheck.db*" | ForEach-Object {
    Copy-Item $_.FullName (Join-Path $pasta ("antes_da_atualizacao_" + $_.Name)) -Force
  }
  Write-Host "Backup do exe anterior: $pasta"
}

Copy-Item build\dist\AsseCheck.exe $exe -Force
Copy-Item (Join-Path $PSScriptRoot "NOVIDADES.txt") (Join-Path $Destino "AsseCheck - novidades.txt") -Force
Write-Host "OK: $exe"
