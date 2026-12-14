# Gera o AsseCheck.exe e copia para a pasta do projeto (C:\ProgramsIA\AsseCheck por padrão).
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
Copy-Item build\dist\AsseCheck.exe $exe -Force
Write-Host "OK: $exe"
