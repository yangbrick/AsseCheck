# AsseCheck

Fiscalizador com checklist da Assebel Contabilidade. Sistema local que roda em um PC do escritório
e é acessado pelo navegador de qualquer computador da rede.

## Como usar

1. Execute `AsseCheck.exe` no PC que será o servidor. Uma janela preta mostra os endereços de acesso
   (ex.: `http://192.168.0.10:8080`). Mantenha essa janela aberta.
2. Nos outros PCs, abra o endereço mostrado no navegador.
3. Primeiro acesso: login `admin`, senha `admin` (o sistema obriga a trocar).

Os dados ficam em `assecheck.db`, na mesma pasta do `.exe`. A porta fica em `config.json`.
Faça backup pelo menu **Cadastros → Baixar backup** ou copiando o `assecheck.db`.

### Liberar no firewall (uma vez, no PC servidor, PowerShell como administrador)

```powershell
New-NetFirewallRule -DisplayName "AsseCheck" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow -Profile Private,Domain
```

## Funcionalidades

- Login e senha, perfis **Usuário** e **Supervisor**.
- Cada usuário vê só as empresas atribuídas a ele (uma empresa pode ter vários responsáveis).
- Tela inicial com quantidade de empresas pendentes e percentual do total na competência.
- Checklist fiscal por empresa e competência (modelo editável em **Cadastros → Checklist**).
- Alterações em lote: marcar item, iniciar, finalizar, reabrir, atribuir/remover responsável;
  no cadastro, importar empresas coladas do Excel e alterar regime/ativar/inativar em lote.
- Ao finalizar, registra usuário, data/hora e o tempo total da empresa (do início ao fim).
- Supervisor: andamento por usuário, logs de todos com filtros e exportação CSV.

## Desenvolvimento

```powershell
python -m pip install -r requirements.txt
python app.py
```

Gerar o executável (copia para a pasta do projeto):

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

Stack: Python 3.12, Flask, Waitress, SQLite, PyInstaller.
