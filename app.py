"""AsseCheck - Fiscalizador com checklist (Assebel Contabilidade).

Servidor local (Flask + Waitress + SQLite) acessado pelo navegador
a partir de qualquer PC da rede do escritório.
"""
import csv
import glob as globmod
import html as htmlmod
import html.parser as htmlparser
import io
import json
import mimetypes
import os
import re
import smtplib
import ssl
import secrets
import socket
import sqlite3
import time
import sys
import threading
import webbrowser
from datetime import datetime, date
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from functools import wraps

from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, send_file, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from markupsafe import Markup

import condicoes as condicoes_mod
import unicodedata
import simples
import guias as guias_mod
import relatorios as relatorios_mod

VERSION = "1.19"


# --------------------------------------------------------------------------
# Caminhos: dados ficam ao lado do .exe; templates/estáticos dentro do pacote
# --------------------------------------------------------------------------
def data_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def res_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


DATA_DIR = data_dir()
DB_PATH = os.path.join(DATA_DIR, "assecheck.db")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

app = Flask(__name__,
            template_folder=os.path.join(res_dir(), "templates"),
            static_folder=os.path.join(res_dir(), "static"))

STATUS_TAREFA = {"pendente": "Não iniciada", "andamento": "Em andamento", "concluida": "Concluída"}
STATUS_ITEM = {"pendente": "Pendente", "ok": "Feito", "na": "Não se aplica"}
STATUS_PEDIDO = {"pendente": "Aguardando", "aprovado": "Aprovado", "recusado": "Recusado"}

PERFIS = {"admin": "Administrador", "supervisor": "Supervisor", "usuario": "Usuário"}
PERMISSOES = [
    ("ver_todas", "Ver todas as empresas e o andamento de todos"),
    ("ver_logs", "Ver os logs de todos os usuários"),
    ("reabrir", "Reabrir empresas finalizadas (e receber pedidos de reabertura)"),
    ("lote", "Usar alterações em lote"),
    ("checklist_empresa", "Adicionar, editar e remover itens do checklist de uma empresa"),
    ("empresas", "Cadastrar e editar todas as empresas (cada um já edita as próprias)"),
    ("atribuir", "Atribuir empresas a outros usuários"),
    ("usuarios", "Cadastrar usuários"),
    ("relatorios", "Ver o relatório mensal (tempos e quem finalizou)"),
    ("fechar_competencia", "Fechar competência (trava o mês)"),
    ("config_email", "Configurar e-mail, modelos e mensagens prontas"),
]
# permissões que só valem para Supervisor (e Administrador); Usuário comum precisa pedir
SO_SUPERVISOR = {"ver_logs", "empresas", "reabrir", "atribuir"}
# liberadas para todos os usuários (v1.12): modelos de checklist
PARA_TODOS = {"checklist_modelo"}
PERM_PADRAO = {
    "supervisor": [p for p, _ in PERMISSOES if p != "atribuir"],
    "usuario": ["lote", "checklist_empresa"],
}

OBRIGACOES_PADRAO = ["DAS", "DIFAL", "ICMS", "ICMS-ST", "ISS", "IRRF", "CRF (PIS/COFINS/CSLL retidos)", "PIS",
                     "COFINS", "IPI", "INSS", "FGTS", "Exportação"]

CHECKLIST_PROVISORIO = [
    ("Entradas", "Importar XMLs de notas fiscais de entrada (NF-e/CT-e)"),
    ("Entradas", "Conferir notas de entrada lançadas x SEFAZ/SIEG"),
    ("Entradas", "Lançar notas de serviços tomados e retenções"),
    ("Saídas", "Importar XMLs de notas fiscais de saída (NF-e/NFC-e)"),
    ("Saídas", "Conferir canceladas/inutilizadas e sequência numérica"),
    ("Saídas", "Lançar notas de serviços prestados (NFS-e)"),
    ("Apuração", "Conferir CFOP, CST e alíquotas"),
    ("Apuração", "Apurar ICMS / ICMS-ST / DIFAL"),
    ("Apuração", "Apurar IPI (se aplicável)"),
    ("Apuração", "Apurar PIS/COFINS"),
    ("Apuração", "Apurar ISS"),
    ("Apuração", "Calcular Simples Nacional (PGDAS-D)"),
    ("Obrigações", "Transmitir EFD ICMS/IPI (SPED Fiscal)"),
    ("Obrigações", "Transmitir EFD-Contribuições"),
    ("Obrigações", "Transmitir EFD-Reinf / DCTFWeb"),
    ("Obrigações", "Declarações estaduais/municipais (GIA, DeSTDA, DMS)"),
    ("Guias", "Emitir guias de impostos"),
    ("Guias", "Enviar guias e relatórios ao cliente"),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS usuarios(
  id INTEGER PRIMARY KEY,
  nome TEXT NOT NULL,
  login TEXT NOT NULL UNIQUE COLLATE NOCASE,
  senha_hash TEXT NOT NULL,
  perfil TEXT NOT NULL DEFAULT 'usuario',
  ativo INTEGER NOT NULL DEFAULT 1,
  trocar_senha INTEGER NOT NULL DEFAULT 1,
  criado_em TEXT);
CREATE TABLE IF NOT EXISTS empresas(
  id INTEGER PRIMARY KEY,
  codigo TEXT,
  nome TEXT NOT NULL,
  cnpj TEXT,
  regime TEXT,
  ativa INTEGER NOT NULL DEFAULT 1,
  criado_em TEXT);
CREATE TABLE IF NOT EXISTS usuario_empresa(
  usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  PRIMARY KEY(usuario_id, empresa_id));
CREATE TABLE IF NOT EXISTS checklist_itens(
  id INTEGER PRIMARY KEY,
  ordem INTEGER NOT NULL DEFAULT 0,
  grupo TEXT,
  descricao TEXT NOT NULL,
  ativo INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS tarefas(
  id INTEGER PRIMARY KEY,
  empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  competencia TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pendente',
  iniciado_em TEXT, iniciado_por INTEGER,
  finalizado_em TEXT, finalizado_por INTEGER,
  UNIQUE(empresa_id, competencia));
CREATE TABLE IF NOT EXISTS tarefa_itens(
  tarefa_id INTEGER NOT NULL REFERENCES tarefas(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES checklist_itens(id),
  status TEXT NOT NULL DEFAULT 'pendente',
  obs TEXT,
  usuario_id INTEGER,
  atualizado_em TEXT,
  PRIMARY KEY(tarefa_id, item_id));
CREATE TABLE IF NOT EXISTS logs(
  id INTEGER PRIMARY KEY,
  criado_em TEXT NOT NULL,
  usuario_id INTEGER,
  acao TEXT NOT NULL,
  empresa_id INTEGER,
  competencia TEXT,
  detalhe TEXT,
  ip TEXT);
CREATE TABLE IF NOT EXISTS config(chave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE IF NOT EXISTS empresa_item_oculto(
  id INTEGER PRIMARY KEY,
  empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES checklist_itens(id),
  desde TEXT, ate TEXT, tipo TEXT NOT NULL DEFAULT 'removido',
  usuario_id INTEGER, criado_em TEXT);
CREATE TABLE IF NOT EXISTS usuario_permissao(
  usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  permissao TEXT NOT NULL,
  PRIMARY KEY(usuario_id, permissao));
CREATE TABLE IF NOT EXISTS pedidos_reabertura(
  id INTEGER PRIMARY KEY,
  tarefa_id INTEGER NOT NULL REFERENCES tarefas(id) ON DELETE CASCADE,
  empresa_id INTEGER, competencia TEXT,
  solicitante_id INTEGER, destinatario_id INTEGER, motivo TEXT,
  status TEXT NOT NULL DEFAULT 'pendente',
  criado_em TEXT, resolvido_em TEXT, resolvido_por INTEGER, resposta TEXT);
CREATE INDEX IF NOT EXISTS ix_logs_data ON logs(criado_em);
CREATE INDEX IF NOT EXISTS ix_tarefas_comp ON tarefas(competencia);
"""


# --------------------------------------------------------------------------
# Banco de dados
# --------------------------------------------------------------------------
def agora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=30000")
    return con


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def close_db(exc):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def init_db():
    con = connect()
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    cols = [r[1] for r in con.execute("PRAGMA table_info(checklist_itens)").fetchall()]
    if "empresa_id" not in cols:  # v1.2: itens próprios de uma empresa (NULL = modelo geral)
        con.execute("ALTER TABLE checklist_itens ADD COLUMN empresa_id INTEGER REFERENCES empresas(id)")
    # v1.3: cada item vale de `desde` (inclusive) até `ate` (exclusive), em competências AAAA-MM
    for col in ("desde TEXT", "ate TEXT", "origem_id INTEGER"):
        if col.split()[0] not in cols:
            con.execute(f"ALTER TABLE checklist_itens ADD COLUMN {col}")
    # v1.5: Simples Nacional (anexos, exportação, faturamento, RBT12) e exclusão de usuários
    def add_cols(tabela, defs):
        tem = [r[1] for r in con.execute(f"PRAGMA table_info({tabela})").fetchall()]
        for d in defs:
            if d.split()[0] not in tem:
                con.execute(f"ALTER TABLE {tabela} ADD COLUMN {d}")
    add_cols("empresas", ["anexos TEXT", "exportacao INTEGER NOT NULL DEFAULT 0"])
    add_cols("tarefas", ["rbt12_informado REAL"])
    add_cols("tarefas", ["rbt12_ext_informado REAL"])  # v1.16: RBT12 da exportação (mercado externo)
    add_cols("usuarios", ["apagado INTEGER NOT NULL DEFAULT 0"])
    con.executescript("""
        CREATE TABLE IF NOT EXISTS faturamento(
          tarefa_id INTEGER NOT NULL REFERENCES tarefas(id) ON DELETE CASCADE,
          anexo TEXT NOT NULL,
          receita_interna REAL NOT NULL DEFAULT 0,
          receita_exportacao REAL NOT NULL DEFAULT 0,
          usuario_id INTEGER, atualizado_em TEXT,
          PRIMARY KEY(tarefa_id, anexo));
        CREATE TABLE IF NOT EXISTS logs_exportados_ids(log_id INTEGER PRIMARY KEY);""")
    # v1.6: e-mails, mensagens prontas e fechamento de competência
    add_cols("empresas", ["email TEXT", "pasta TEXT"])
    # v1.7: CCO, mensagens prontas com assunto/cc/cco/anexos, partes condicionais e anexos por empresa
    add_cols("empresas", ["anexos_email TEXT"])
    con.executescript("""
        CREATE TABLE IF NOT EXISTS emails(
          id INTEGER PRIMARY KEY,
          tarefa_id INTEGER REFERENCES tarefas(id) ON DELETE SET NULL,
          empresa_id INTEGER, competencia TEXT,
          para TEXT, cc TEXT, assunto TEXT, corpo TEXT, anexos TEXT,
          status TEXT NOT NULL DEFAULT 'rascunho',
          criado_em TEXT, criado_por INTEGER, atualizado_em TEXT, atualizado_por INTEGER,
          enviado_em TEXT, enviado_por INTEGER, erro TEXT);
        CREATE INDEX IF NOT EXISTS ix_emails_tarefa ON emails(tarefa_id);
        CREATE TABLE IF NOT EXISTS email_mensagens(
          id INTEGER PRIMARY KEY, titulo TEXT NOT NULL, corpo TEXT, ordem INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS empresa_mensagem(
          empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
          mensagem_id INTEGER NOT NULL REFERENCES email_mensagens(id) ON DELETE CASCADE,
          anexos TEXT, PRIMARY KEY(empresa_id, mensagem_id));
        CREATE TABLE IF NOT EXISTS tarefa_partes(
          tarefa_id INTEGER NOT NULL REFERENCES tarefas(id) ON DELETE CASCADE,
          mensagem_id INTEGER NOT NULL REFERENCES email_mensagens(id) ON DELETE CASCADE,
          PRIMARY KEY(tarefa_id, mensagem_id));
        CREATE TABLE IF NOT EXISTS pedidos_cadastro(
          id INTEGER PRIMARY KEY, empresa_id INTEGER REFERENCES empresas(id) ON DELETE CASCADE,
          solicitante_id INTEGER, destinatario_id INTEGER, dados TEXT, motivo TEXT,
          status TEXT NOT NULL DEFAULT 'pendente', criado_em TEXT, resolvido_em TEXT, resolvido_por INTEGER,
          resposta TEXT);
        CREATE TABLE IF NOT EXISTS competencias_fechadas(
          competencia TEXT PRIMARY KEY, fechado_em TEXT, fechado_por INTEGER);""")
    add_cols("emails", ["cco TEXT", "assunto_enviado TEXT", "corpo_enviado TEXT"])
    # v1.8: vários modelos de checklist, obrigações da empresa, condições do e-mail, mensagens por usuário
    add_cols("checklist_itens", ["modelo_id INTEGER"])
    add_cols("usuarios", ["assinatura TEXT"])
    add_cols("email_mensagens", ["usuario_id INTEGER"])
    con.executescript("""
        CREATE TABLE IF NOT EXISTS checklist_modelos(id INTEGER PRIMARY KEY, nome TEXT NOT NULL, ativo INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS empresa_modelo(
          empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
          modelo_id INTEGER NOT NULL, desde TEXT NOT NULL, PRIMARY KEY(empresa_id, desde));
        CREATE TABLE IF NOT EXISTS obrigacoes(id INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE, ordem INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS empresa_obrigacao(
          empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
          obrigacao_id INTEGER NOT NULL REFERENCES obrigacoes(id) ON DELETE CASCADE,
          PRIMARY KEY(empresa_id, obrigacao_id));
        CREATE TABLE IF NOT EXISTS tarefa_condicoes(
          tarefa_id INTEGER NOT NULL REFERENCES tarefas(id) ON DELETE CASCADE,
          nome TEXT NOT NULL, PRIMARY KEY(tarefa_id, nome));""")
    if not con.execute("SELECT 1 FROM checklist_modelos").fetchone():
        con.execute("INSERT INTO checklist_modelos(id, nome) VALUES(1, 'Padrão')")
    if not con.execute("SELECT 1 FROM obrigacoes").fetchone():
        for i, nome in enumerate(OBRIGACOES_PADRAO, start=1):
            con.execute("INSERT INTO obrigacoes(nome, ordem) VALUES(?,?)", (nome, i * 10))
    if not con.execute("SELECT 1 FROM config WHERE chave='condicoes_v18'").fetchone():
        # v1.7 marcava "partes" por mensagem; vira condição com o título da mensagem
        con.execute("INSERT OR IGNORE INTO tarefa_condicoes(tarefa_id, nome) SELECT tp.tarefa_id, m.titulo "
                    "FROM tarefa_partes tp JOIN email_mensagens m ON m.id=tp.mensagem_id")
        con.execute("INSERT INTO config(chave, valor) VALUES('condicoes_v18', ?)", (agora(),))
    # v1.9: tempo somando só os períodos trabalhados (reabertura conta do reabrir ao novo fechamento),
    # itens ligados a impostos, links nos itens, anexos por empresa e imposto
    add_cols("tarefas", ["tempo_acumulado INTEGER", "reaberto_em TEXT"])
    add_cols("checklist_itens", ["obrigacao TEXT", "link TEXT", "link_texto TEXT"])
    add_cols("empresa_obrigacao", ["anexos TEXT"])
    add_cols("emails", ["avisos TEXT"])
    # v1.10: cidade/UF, "sem e-mail", controle por competência (WhatsApp/obs.) e ordens por usuário
    add_cols("empresas", ["cidade TEXT", "uf TEXT", "sem_email INTEGER NOT NULL DEFAULT 0"])
    con.executescript("""
        CREATE TABLE IF NOT EXISTS tarefa_controle(
          tarefa_id INTEGER PRIMARY KEY REFERENCES tarefas(id) ON DELETE CASCADE,
          whats INTEGER NOT NULL DEFAULT 0, whats_em TEXT, whats_por INTEGER,
          obs TEXT, obs_em TEXT, obs_por INTEGER);
        CREATE TABLE IF NOT EXISTS usuario_ordens(
          id INTEGER PRIMARY KEY, usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
          nome TEXT NOT NULL, empresas TEXT);
        CREATE TABLE IF NOT EXISTS usuario_pref(
          usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
          chave TEXT NOT NULL, valor TEXT, PRIMARY KEY(usuario_id, chave));""")
    if not con.execute("SELECT 1 FROM config WHERE chave='tempo_v19'").fetchone():
        migra_tempos(con)
        con.execute("INSERT INTO config(chave, valor) VALUES('tempo_v19', ?)", (agora(),))
    add_cols("tarefas", ["tempo_antes_v110 INTEGER"])
    con.execute("CREATE INDEX IF NOT EXISTS ix_logs_emp_comp ON logs(empresa_id, competencia, criado_em)")
    con.execute("CREATE INDEX IF NOT EXISTS ix_tarefas_comp ON tarefas(competencia, empresa_id)")
    if not con.execute("SELECT 1 FROM config WHERE chave='tempo_v110'").fetchone():
        con.execute("UPDATE tarefas SET tempo_antes_v110=tempo_acumulado WHERE tempo_antes_v110 IS NULL")
        migra_tempos_ativos(con)
        con.execute("INSERT INTO config(chave, valor) VALUES('tempo_v110', ?)", (agora(),))
    add_cols("email_mensagens", ["assunto TEXT", "cc TEXT", "cco TEXT", "anexos TEXT",
                                 "condicional INTEGER NOT NULL DEFAULT 0", "auto_anexo INTEGER NOT NULL DEFAULT 0"])
    # v1.14: Para nas mensagens prontas, conta de envio de cada usuário e destinatários lembrados por empresa
    add_cols("email_mensagens", ["para TEXT"])
    add_cols("usuarios", ["smtp_host TEXT", "smtp_porta TEXT", "smtp_seguranca TEXT", "smtp_usuario TEXT",
                          "smtp_senha TEXT", "email_remetente TEXT", "email_nome TEXT"])
    add_cols("empresas", ["para_sugerido TEXT"])
    add_cols("emails", ["para_sugerido TEXT"])
    # v1.16: rascunho refeito ao abrir enquanto ninguém editou; campos novos da empresa; observações gerais
    add_cols("emails", ["editado INTEGER NOT NULL DEFAULT 1", "extras TEXT", "montado_em TEXT"])
    if not con.execute("SELECT 1 FROM config WHERE chave='rascunhos_v1161'").fetchone():
        # rascunhos de antes da 1.16 que nunca foram salvos por ninguém contam como não editados
        con.execute("UPDATE emails SET editado=0 WHERE status<>'enviado' AND COALESCE(atualizado_em,'')=COALESCE(criado_em,'') "
                    "AND COALESCE(atualizado_por,0)=COALESCE(criado_por,0)")
        con.execute("INSERT INTO config(chave, valor) VALUES('rascunhos_v1161', ?)", (agora(),))
    add_cols("empresas", ["certificado TEXT", "pasta_notas TEXT"])
    # v1.17: empréstimo de empresas a outro usuário por um período de competências
    con.execute("CREATE TABLE IF NOT EXISTS emprestimos("
                "id INTEGER PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE, "
                "dono_id INTEGER NOT NULL, para_id INTEGER NOT NULL, comp_ini TEXT NOT NULL, comp_fim TEXT NOT NULL, "
                "status TEXT NOT NULL DEFAULT 'ativo', criado_em TEXT, criado_por INTEGER, "
                "cancelado_em TEXT, cancelado_por INTEGER, fim_original TEXT, devolvido_em TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS ix_emprestimos ON emprestimos(empresa_id, status)")
    # v1.17: NFS-e retroativas importadas da planilha do AutoConsulta
    con.execute("CREATE TABLE IF NOT EXISTS nfse_retro_importacoes("
                "id INTEGER PRIMARY KEY, arquivo TEXT, criado_em TEXT, usuario_id INTEGER, n_notas INTEGER, "
                "n_novas INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS nfse_retro("
                "id INTEGER PRIMARY KEY, importacao_id INTEGER, empresa_id INTEGER REFERENCES empresas(id) "
                "ON DELETE SET NULL, cnpj_empresa TEXT, nome_empresa TEXT, tipo TEXT, numero TEXT, serie TEXT, "
                "chave TEXT NOT NULL, data TEXT, competencia TEXT, emissao TEXT, contraparte TEXT, valor REAL, "
                "cancelada INTEGER NOT NULL DEFAULT 0, exterior INTEGER NOT NULL DEFAULT 0, criado_em TEXT, "
                "fechada_na_importacao INTEGER NOT NULL DEFAULT 0, ciente_por INTEGER, ciente_em TEXT, "
                "UNIQUE(cnpj_empresa, tipo, chave))")
    con.execute("CREATE INDEX IF NOT EXISTS ix_nfse_retro ON nfse_retro(empresa_id, competencia)")
    # v1.18: caminho da pasta de notas confirmado pelo usuário (pasta com muitas subpastas)
    add_cols("empresas", ["pasta_notas_ok TEXT"])
    con.execute("CREATE TABLE IF NOT EXISTS empresa_obs("
                "id INTEGER PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE, "
                "texto TEXT NOT NULL, usuario_id INTEGER, criado_em TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS empresa_destinatarios("
                "empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE, "
                "email TEXT NOT NULL COLLATE NOCASE, usado_em TEXT, UNIQUE(empresa_id, email))")
    if not con.execute("SELECT 1 FROM config WHERE chave='permissoes_v16'").fetchone():
        # supervisores já existentes recebem as permissões novas da v1.6
        for (uid,) in con.execute("SELECT id FROM usuarios WHERE perfil='supervisor'").fetchall():
            for p in ("relatorios", "fechar_competencia", "config_email"):
                con.execute("INSERT OR IGNORE INTO usuario_permissao VALUES(?,?)", (uid, p))
        con.execute("INSERT INTO config(chave, valor) VALUES('permissoes_v16', ?)", (agora(),))
    ocols = [r[1] for r in con.execute("PRAGMA table_info(empresa_item_oculto)").fetchall()]
    if "desde" not in ocols:
        con.executescript("""
            ALTER TABLE empresa_item_oculto RENAME TO _oculto_v12;
            CREATE TABLE empresa_item_oculto(
              id INTEGER PRIMARY KEY,
              empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
              item_id INTEGER NOT NULL REFERENCES checklist_itens(id),
              desde TEXT, ate TEXT, tipo TEXT NOT NULL DEFAULT 'removido',
              usuario_id INTEGER, criado_em TEXT);
            INSERT INTO empresa_item_oculto(empresa_id, item_id, usuario_id, criado_em)
              SELECT empresa_id, item_id, usuario_id, criado_em FROM _oculto_v12;
            DROP TABLE _oculto_v12;""")
    if con.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 0:
        con.execute(
            "INSERT INTO usuarios(nome, login, senha_hash, perfil, trocar_senha, criado_em) VALUES(?,?,?,?,1,?)",
            ("Administrador", "admin", generate_password_hash("admin"), "admin", agora()))
    if not con.execute("SELECT 1 FROM config WHERE chave='permissoes_v13'").fetchone():
        # v1.3: o login "admin" original vira Administrador; os demais recebem as permissões padrão do perfil
        con.execute("UPDATE usuarios SET perfil='admin' WHERE login='admin' AND perfil='supervisor'")
        if not con.execute("SELECT 1 FROM usuarios WHERE perfil='admin'").fetchone():
            con.execute("UPDATE usuarios SET perfil='admin' WHERE id=(SELECT MIN(id) FROM usuarios "
                        "WHERE perfil='supervisor')")
        for uid, perfil in con.execute("SELECT id, perfil FROM usuarios").fetchall():
            for p in PERM_PADRAO.get(perfil, []):
                con.execute("INSERT OR IGNORE INTO usuario_permissao VALUES(?,?)", (uid, p))
        con.execute("INSERT INTO config(chave, valor) VALUES('permissoes_v13', ?)", (agora(),))
    if con.execute("SELECT COUNT(*) FROM checklist_itens").fetchone()[0] == 0:
        for i, (grupo, desc) in enumerate(CHECKLIST_PROVISORIO, start=1):
            con.execute("INSERT INTO checklist_itens(ordem, grupo, descricao) VALUES(?,?,?)", (i * 10, grupo, desc))
    row = con.execute("SELECT valor FROM config WHERE chave='secret_key'").fetchone()
    if row:
        key = row[0]
    else:
        key = secrets.token_hex(32)
        con.execute("INSERT INTO config(chave, valor) VALUES('secret_key', ?)", (key,))
    con.commit()
    con.close()
    app.secret_key = key


def log(acao, empresa_id=None, competencia=None, detalhe=None, usuario_id=None):
    if usuario_id is None and g.get("user") is not None:
        usuario_id = g.user["id"]
    db().execute(
        "INSERT INTO logs(criado_em, usuario_id, acao, empresa_id, competencia, detalhe, ip) VALUES(?,?,?,?,?,?,?)",
        (agora(), usuario_id, acao, empresa_id, competencia, detalhe, request.remote_addr if request else None))


# --------------------------------------------------------------------------
# Competência
# --------------------------------------------------------------------------
def comp_padrao():
    hoje = date.today()
    ano, mes = (hoje.year, hoje.month - 1) if hoje.month > 1 else (hoje.year - 1, 12)
    return f"{ano:04d}-{mes:02d}"


def comp_lista():
    hoje = date.today()
    ano, mes = hoje.year, hoje.month
    out = []
    for _ in range(14):
        out.append(f"{ano:04d}-{mes:02d}")
        mes -= 1
        if mes == 0:
            ano, mes = ano - 1, 12
    return out


def comp_atual():
    c = session.get("competencia")
    if not c or len(c) != 7:
        c = comp_padrao()
    return c


def fmt_comp(c):
    return f"{c[5:7]}/{c[0:4]}" if c and len(c) == 7 else (c or "")


def ensure_tarefas(comp):
    db().execute("INSERT OR IGNORE INTO tarefas(empresa_id, competencia) SELECT id, ? FROM empresas WHERE ativa=1",
                 (comp,))
    db().commit()


# --------------------------------------------------------------------------
# Filtros de template
# --------------------------------------------------------------------------
def parse_dt(s):
    if not s:
        return None
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


@app.template_filter("dt")
def f_dt(s):
    d = parse_dt(s)
    return d.strftime("%d/%m/%Y %H:%M") if d else ""


@app.template_filter("comp")
def f_comp(c):
    return fmt_comp(c)


def duracao_seg(inicio, fim=None):
    a = parse_dt(inicio)
    if not a:
        return None
    b = parse_dt(fim) if fim else datetime.now()
    return max(0, int((b - a).total_seconds()))


def fmt_dur(seg):
    if seg is None:
        return ""
    m = seg // 60
    d, m = divmod(m, 1440)
    h, m = divmod(m, 60)
    if d:
        return f"{d}d {h}h {m:02d}min"
    if h:
        return f"{h}h {m:02d}min"
    return f"{m}min"


ENVIO_LOCK = threading.Lock()
PAUSA_SEG = 20 * 60  # sem nenhuma ação por mais que isso, o tempo para de contar (a empresa ficou parada)


def seg_ativos(empresa_id, comp, desde, ate=None, con=None):
    """Tempo de trabalho entre `desde` e `ate` (agora, se None): soma os intervalos entre as ações registradas
    na empresa (marcar item, faturamento, e-mail...), mas cada intervalo conta no máximo PAUSA_SEG.
    Assim, uma empresa aberta e esquecida de um dia para o outro não soma horas de relógio."""
    if not desde:
        return 0
    con = con or db()
    fim = ate or agora()
    quando = [r[0] for r in con.execute(
        "SELECT criado_em FROM logs WHERE empresa_id=? AND competencia=? AND criado_em>=? AND criado_em<=? "
        "ORDER BY criado_em", (empresa_id, comp, desde, fim))]
    marcos = [desde] + quando + ([fim] if ate else [])
    total = sum(min(duracao_seg(a, b) or 0, PAUSA_SEG) for a, b in zip(marcos, marcos[1:]))
    if not ate:  # aberta agora: conta até a última ação + no máximo uma pausa
        total += min(duracao_seg(marcos[-1], fim) or 0, PAUSA_SEG)
    return total


def tempo_seg(t):
    """Tempo trabalhado na empresa: soma os períodos de trabalho (início → finalizar; reaberta → finalizar de
    novo), contando só enquanto há ações, sem as horas em que a empresa ficou parada."""
    if not t["iniciado_em"]:
        return None
    acum = t["tempo_acumulado"]
    if acum is None:  # tarefa antiga sem o cálculo novo
        return duracao_seg(t["iniciado_em"], t["finalizado_em"])
    if t["status"] != "concluida":
        acum += seg_ativos(t["empresa_id"], t["competencia"], t["reaberto_em"] or t["iniciado_em"])
    return acum


def link_item(it):
    """Link do item do checklist: site abre numa aba nova; pasta/arquivo do PC copia o caminho."""
    link = (it["link"] or "").strip() if "link" in it.keys() else ""
    if not link:
        return ""
    texto = htmlmod.escape((it["link_texto"] or "").strip() or link)
    if re.match(r"^[a-zA-Z]:[\\/]|^\\\\", link) or link.lower().startswith("file:"):
        cam = htmlmod.escape(link)
        return Markup(f' <button type="button" class="link-item link-pasta" data-caminho="{cam}" '
                      f'title="Copia o caminho {cam}: cole no Explorador de Arquivos (Win+E)"><svg class="ic" aria-hidden="true"><use href="/static/icones.svg#pasta"/></svg> {texto}</button>')
    if not re.match(r"^[a-z][a-z0-9+.-]*://", link, re.I) and not link.lower().startswith("mailto:"):
        link = "https://" + link
    return Markup(f' <a class="link-item" href="{htmlmod.escape(link)}" target="_blank" rel="noopener"><svg class="ic" aria-hidden="true"><use href="/static/icones.svg#link"/></svg> {texto}</a>')


app.jinja_env.globals["link_item"] = link_item
def ic(nome):
    """Ícone SVG (v1.13) no lugar de emoji: igual em qualquer Windows/navegador."""
    return Markup(f'<svg class="ic" aria-hidden="true"><use href="/static/icones.svg?v={VERSION}#{nome}"/></svg>')


app.jinja_env.globals["ic"] = ic
app.jinja_env.globals["variaveis_lista"] = lambda: variaveis_lista()
app.jinja_env.globals["nomes_obrigacoes"] = lambda: [r[0] for r in db().execute(
    "SELECT nome FROM obrigacoes ORDER BY ordem, nome")]


@app.template_filter("dur")
def f_dur(t):
    return fmt_dur(tempo_seg(t))


def migra_tempos_ativos(con):
    """v1.10: refaz o tempo pelos logs contando só o tempo com ações (sem as horas paradas).
    Tarefas sem logs do período (log apagado) mantêm o tempo que já tinham."""
    for tid, eid, comp, status, ini, acum_antigo in con.execute(
            "SELECT id, empresa_id, competencia, status, iniciado_em, tempo_acumulado FROM tarefas "
            "WHERE iniciado_em IS NOT NULL").fetchall():
        ev = con.execute("SELECT acao, criado_em FROM logs WHERE empresa_id=? AND competencia=? AND acao IN "
                         "('Iniciou empresa','Finalizou empresa','Reabriu empresa') ORDER BY id", (eid, comp)).fetchall()
        if not any(a == "Finalizou empresa" for a, _ in ev) and status == "concluida":
            continue
        inicio, acum, reaberto = ini, 0, None
        for acao, quando in ev:
            if acao == "Reabriu empresa":
                inicio = reaberto = quando
            elif acao == "Finalizou empresa" and inicio:
                acum += seg_ativos(eid, comp, inicio, quando, con)
                inicio = None
        if status == "concluida":
            con.execute("UPDATE tarefas SET tempo_acumulado=? WHERE id=?", (acum, tid))
        else:
            con.execute("UPDATE tarefas SET tempo_acumulado=?, reaberto_em=? WHERE id=?",
                        (acum if reaberto else 0, reaberto, tid))


def migra_tempos(con):
    """Recalcula o tempo das tarefas já existentes pelos logs de início/fim/reabertura."""
    eventos = {}
    for r in con.execute("SELECT empresa_id, competencia, acao, criado_em FROM logs WHERE acao IN "
                         "('Iniciou empresa','Finalizou empresa','Reabriu empresa') ORDER BY id"):
        eventos.setdefault((r[0], r[1]), []).append((r[2], r[3]))
    for t in con.execute("SELECT id, empresa_id, competencia, status, iniciado_em, finalizado_em FROM tarefas "
                         "WHERE iniciado_em IS NOT NULL").fetchall():
        tid, eid, comp, status, ini, fim = t
        inicio, acum, reaberto = ini, 0, None
        for acao, quando in eventos.get((eid, comp), []):
            if acao == "Reabriu empresa":
                inicio = reaberto = quando
            elif acao == "Finalizou empresa" and inicio:
                acum += duracao_seg(inicio, quando) or 0
                inicio = None
        if status == "concluida":
            if not any(a == "Finalizou empresa" for a, _ in eventos.get((eid, comp), [])):
                acum = duracao_seg(ini, fim) or 0
            con.execute("UPDATE tarefas SET tempo_acumulado=?, reaberto_em=NULL WHERE id=?", (acum, tid))
        else:
            con.execute("UPDATE tarefas SET tempo_acumulado=?, reaberto_em=? WHERE id=?",
                        (acum if reaberto else 0, reaberto, tid))


@app.context_processor
def inject():
    n_pedidos = n_pedidos_para(g.user["id"]) if g.get("user") is not None else 0
    return {
        "pode": pode,
        "pode_atribuir": pode_atribuir,
        "pode_editar_empresa": pode_editar_empresa,
        "pode_acessar": pode_acessar,
        "PERFIS": PERFIS,
        "n_pedidos": n_pedidos,
        "n_rascunhos": n_rascunhos(),
        "ANEXOS": simples.ANEXOS,
        "SO_SUPERVISOR": SO_SUPERVISOR,
        "comp_fechada": comp_fechada,
        "user": g.get("user"),
        "comp": comp_atual() if g.get("user") else None,
        "comps": comp_lista(),
        "STATUS_TAREFA": STATUS_TAREFA,
        "STATUS_ITEM": STATUS_ITEM,
        "csrf": csrf_token,
        "VERSION": VERSION,
    }


# --------------------------------------------------------------------------
# Autenticação / segurança
# --------------------------------------------------------------------------
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


@app.before_request
def before():
    g.user = None
    g.perms = set()
    uid = session.get("uid")
    if uid:
        u = db().execute("SELECT * FROM usuarios WHERE id=? AND ativo=1", (uid,)).fetchone()
        if u:
            g.user = u
            g.perms = {r[0] for r in db().execute("SELECT permissao FROM usuario_permissao WHERE usuario_id=?",
                                                  (uid,)).fetchall()}
        else:
            session.clear()
    if request.method == "POST":
        if request.form.get("_csrf") != session.get("_csrf"):
            abort(400, "Formulário expirado. Volte, recarregue a página e tente novamente.")


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if g.user is None:
            return redirect(url_for("login", next=request.path))
        if g.user["trocar_senha"] and request.endpoint not in ("trocar_senha", "logout"):
            return redirect(url_for("trocar_senha"))
        return f(*a, **k)
    return w


def is_admin():
    return g.get("user") is not None and g.user["perfil"] == "admin"


def pode(perm):
    """Administrador pode tudo; os demais conforme as permissões dadas pelo administrador."""
    if is_admin():
        return True
    if perm in PARA_TODOS:
        return g.get("user") is not None
    if perm == "ver_logs" and log_so_admin():
        return False
    if perm in SO_SUPERVISOR and (g.get("user") is None or g.user["perfil"] != "supervisor"):
        return False
    return perm in g.get("perms", set())


def interno(url, padrao="/"):
    """Só deixa voltar para páginas do próprio sistema (evita redirecionar para outro site)."""
    url = (url or "").strip()
    if not url.startswith("/") or url.startswith("//") or url.startswith("/\\") or "\\" in url[:3]:
        return padrao
    return url


def pode_atribuir():
    """Administrador, ou Supervisor com a permissão "atribuir", define os responsáveis de cada empresa."""
    return is_admin() or pode("atribuir")


def pode_editar_empresa(empresa_id):
    """Quem tem a permissão "empresas" edita todas; os demais editam as empresas que são suas."""
    if g.get("user") is None:
        return False
    if pode("empresas"):
        return True
    return db().execute("SELECT 1 FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?",
                        (g.user["id"], empresa_id)).fetchone() is not None


def log_so_admin():
    if "log_so_admin" not in g:
        r = db().execute("SELECT valor FROM config WHERE chave='log_so_admin'").fetchone()
        g.log_so_admin = bool(r and r[0] == "1")
    return g.log_so_admin


def perm_required(perm):
    def deco(f):
        @wraps(f)
        @login_required
        def w(*a, **k):
            if not pode(perm):
                abort(403)
            return f(*a, **k)
        return w
    return deco


def admin_required(f):
    @wraps(f)
    @login_required
    def w(*a, **k):
        if not is_admin():
            abort(403)
        return f(*a, **k)
    return w


def usuarios_com_permissao(perm, exceto=None):
    so_sup = " AND u.perfil='supervisor'" if perm in SO_SUPERVISOR else ""
    return db().execute(
        "SELECT u.* FROM usuarios u WHERE u.ativo=1 AND u.apagado=0 AND u.id<>? AND (u.perfil='admin' OR (EXISTS "
        f"(SELECT 1 FROM usuario_permissao p WHERE p.usuario_id=u.id AND p.permissao=?){so_sup})) "
        "ORDER BY u.perfil='admin', u.nome", (exceto or 0, perm)).fetchall()


def sql_minhas(col, comp_sql, uid):
    """v1.17: condição SQL "a empresa `col` é do usuário `uid` na competência `comp_sql`": ele é responsável e não a
    emprestou nessa competência, ou ela foi emprestada para ele nessa competência."""
    uid = int(uid)
    return (f"(({col} IN (SELECT empresa_id FROM usuario_empresa WHERE usuario_id=?1) AND NOT EXISTS "
            f"(SELECT 1 FROM emprestimos em WHERE em.empresa_id={col} AND em.dono_id=?1 AND em.status='ativo' "
            f"AND {comp_sql} BETWEEN em.comp_ini AND em.comp_fim)) OR EXISTS (SELECT 1 FROM emprestimos em2 "
            f"WHERE em2.empresa_id={col} AND em2.para_id=?1 AND em2.status='ativo' "
            f"AND {comp_sql} BETWEEN em2.comp_ini AND em2.comp_fim))").replace("?1", str(uid))


def emprestimo_vigente(empresa_id, comp):
    """Empréstimos ativos da empresa que valem na competência (com os nomes do dono e de quem recebeu)."""
    return db().execute(
        "SELECT em.*, ud.nome AS dono, up.nome AS para FROM emprestimos em LEFT JOIN usuarios ud ON ud.id=em.dono_id "
        "LEFT JOIN usuarios up ON up.id=em.para_id WHERE em.empresa_id=? AND em.status='ativo' "
        "AND ? BETWEEN em.comp_ini AND em.comp_fim ORDER BY em.id", (empresa_id, comp)).fetchall()


def responsavel_de(empresa_id, uid=None):
    uid = uid or g.user["id"]
    return db().execute("SELECT 1 FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?",
                        (uid, empresa_id)).fetchone() is not None


def trava_emprestimo(empresa_id, comp):
    """v1.17: motivo para não deixar o usuário alterar a empresa nesta competência (None = pode).
    - quem emprestou não mexe nas competências emprestadas (só consulta) enquanto o empréstimo valer;
    - quem recebeu uma empresa emprestada (e não é responsável por ela) só mexe nas competências do período."""
    if g.get("user") is None or is_admin():
        return None
    uid = g.user["id"]
    vig = emprestimo_vigente(empresa_id, comp)
    if any(e["para_id"] == uid for e in vig):
        return None
    for e in vig:
        if e["dono_id"] == uid:
            return (f"Esta empresa está emprestada para {e['para']} em {fmt_comp(comp)} "
                    f"(de {fmt_comp(e['comp_ini'])} até {fmt_comp(e['comp_fim'])}). Cancele o empréstimo em "
                    "Cadastros > Empréstimos para mexer nela.")
    if responsavel_de(empresa_id, uid):
        return None
    outros = db().execute("SELECT comp_ini, comp_fim FROM emprestimos WHERE empresa_id=? AND para_id=? "
                          "ORDER BY comp_ini", (empresa_id, uid)).fetchall()
    if outros:
        per = ", ".join(f"{fmt_comp(o['comp_ini'])} a {fmt_comp(o['comp_fim'])}" for o in outros)
        return (f"Esta empresa foi emprestada para você só no período {per}. "
                f"Fora dele ({fmt_comp(comp)}) ela não pode ser alterada nem fechada por você.")
    return None


def pode_acessar(empresa_id, comp=None):
    if pode("ver_todas"):
        return True
    if responsavel_de(empresa_id):  # o dono continua vendo a empresa mesmo emprestada
        return True
    comp = comp or comp_atual()
    return any(e["para_id"] == g.user["id"] for e in emprestimo_vigente(empresa_id, comp))


FALHAS_LOGIN = {}  # (ip, login) -> horários das tentativas erradas
MAX_FALHAS, ESPERA_SEG = 5, 5 * 60


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        lg = request.form.get("login", "").strip()
        pw = request.form.get("senha", "")
        chave = (request.remote_addr, lg.lower())
        agora_ts = time.time()
        recentes = [x for x in FALHAS_LOGIN.get(chave, []) if agora_ts - x < ESPERA_SEG]
        if len(recentes) >= MAX_FALHAS:
            falta = int(ESPERA_SEG - (agora_ts - recentes[0])) // 60 + 1
            flash(f"Muitas tentativas erradas. Aguarde {falta} min e tente de novo.", "erro")
            return render_template("login.html")
        u = db().execute("SELECT * FROM usuarios WHERE login=?", (lg,)).fetchone()
        if u and u["ativo"] and check_password_hash(u["senha_hash"], pw):
            FALHAS_LOGIN.pop(chave, None)
            token = session.get("_csrf")
            session.clear()
            session["_csrf"] = token or secrets.token_hex(16)
            session["uid"] = u["id"]
            session.permanent = True
            log("Login", usuario_id=u["id"])
            db().commit()
            nxt = request.args.get("next") or ""
            return redirect(interno(nxt, url_for("dashboard")))
        FALHAS_LOGIN[chave] = recentes + [agora_ts]
        flash("Login ou senha inválidos.", "erro")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    if g.user:
        log("Logout")
        db().commit()
    session.clear()
    return redirect(url_for("login"))


@app.route("/trocar-senha", methods=["GET", "POST"])
def trocar_senha():
    if g.user is None:
        return redirect(url_for("login"))
    if request.method == "POST":
        atual = request.form.get("atual", "")
        nova = request.form.get("nova", "")
        conf = request.form.get("confirma", "")
        if not check_password_hash(g.user["senha_hash"], atual):
            flash("Senha atual incorreta.", "erro")
        elif len(nova) < 4:
            flash("A nova senha precisa ter pelo menos 4 caracteres.", "erro")
        elif nova != conf:
            flash("A confirmação não confere com a nova senha.", "erro")
        elif nova == atual:
            flash("A nova senha deve ser diferente da atual.", "erro")
        else:
            db().execute("UPDATE usuarios SET senha_hash=?, trocar_senha=0 WHERE id=?",
                         (generate_password_hash(nova), g.user["id"]))
            log("Troca de senha")
            db().commit()
            flash("Senha alterada.", "ok")
            return redirect(url_for("dashboard"))
    return render_template("trocar_senha.html")


@app.route("/competencia", methods=["POST"])
@login_required
def set_competencia():
    c = le_comp(request.form.get("competencia", ""))
    passo = request.form.get("passo", "")
    if passo in ("-1", "1"):
        c = comp_mais(c or comp_atual(), int(passo))
    hoje = date.today().strftime("%Y-%m")
    if c and c > comp_mais(hoje, 3):
        flash(f"Competência {fmt_comp(c)} está longe demais no futuro (vai até {fmt_comp(comp_mais(hoje, 3))}).", "erro")
    elif c:
        session["competencia"] = c
    else:
        flash("Competência inválida: digite no formato MM/AAAA, por exemplo 11/2026.", "erro")
    return redirect(interno(request.form.get("voltar"), url_for("dashboard")))


def le_comp(txt):
    """'11/2026', '11-2026', '112026', '2026-11' ou '11/26' -> '2026-11' (None se inválida)."""
    t = (txt or "").strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", t)
    if m:
        a, mes = int(m.group(1)), int(m.group(2))
    else:
        m = re.fullmatch(r"(\d{1,2})\s*[/.\-]?\s*(\d{4}|\d{2})", t)
        if not m:
            return None
        mes, a = int(m.group(1)), int(m.group(2))
        if a < 100:
            a += 2000
    if not (1 <= mes <= 12 and 2000 <= a <= 2100):
        return None
    return f"{a:04d}-{mes:02d}"


# --------------------------------------------------------------------------
# Consultas de tarefas
# --------------------------------------------------------------------------
def vigente(alias, c):
    """Condição SQL: registro `alias` (com colunas desde/ate) vale na competência `c`."""
    return f"({alias}.desde IS NULL OR {alias}.desde<={c}) AND ({alias}.ate IS NULL OR {alias}.ate>{c})"


def aplica(e, c):
    """Condição SQL: item `ci` vale para a empresa `e` na competência `c`
    (modelo geral não removido para a empresa + itens próprios da empresa)."""
    return (f"ci.ativo=1 AND ((ci.empresa_id IS NULL AND COALESCE(ci.modelo_id, 1)={modelo_sql(e, c)}) "
            f"OR ci.empresa_id={e}) AND {vigente('ci', c)} AND NOT EXISTS "
            f"(SELECT 1 FROM empresa_item_oculto o WHERE o.empresa_id={e} AND o.item_id=ci.id "
            f"AND {vigente('o', c)})")


def modelo_sql(e, c):
    """Subconsulta: modelo de checklist da empresa `e` na competência `c` (1 = Padrão)."""
    return (f"COALESCE((SELECT em.modelo_id FROM empresa_modelo em WHERE em.empresa_id={e} AND em.desde<={c} "
            f"ORDER BY em.desde DESC LIMIT 1), 1)")


def modelo_da_empresa(empresa_id, comp):
    return db().execute(f"SELECT {modelo_sql(':e', ':c')}", {"e": empresa_id, "c": comp}).fetchone()[0]


def obrigacoes_lista():
    return db().execute("SELECT * FROM obrigacoes ORDER BY ordem, nome").fetchall()


def obrigacoes_da_empresa(empresa_id):
    return [r[0] for r in db().execute("SELECT o.nome FROM empresa_obrigacao eo JOIN obrigacoes o ON o.id=eo.obrigacao_id "
                                       "WHERE eo.empresa_id=? ORDER BY o.ordem, o.nome", (empresa_id,))]


def salvar_obrigacoes(empresa_id, ids, anexos=None):
    """Marca os impostos da empresa. `anexos` = {obrigacao_id: caminhos}; None mantém os caminhos já salvos."""
    validos = {r[0] for r in db().execute("SELECT id FROM obrigacoes")}
    antigos = {r[0]: r[1] for r in db().execute("SELECT obrigacao_id, anexos FROM empresa_obrigacao WHERE empresa_id=?",
                                                (empresa_id,))}
    if anexos is None:
        anexos = antigos
    db().execute("DELETE FROM empresa_obrigacao WHERE empresa_id=?", (empresa_id,))
    db().executemany("INSERT INTO empresa_obrigacao(empresa_id, obrigacao_id, anexos) VALUES(?,?,?)",
                     [(empresa_id, i, anexos.get(i) or "") for i in ids if i in validos])


def ids_do_form(campo):
    return {int(x) for x in request.form.getlist(campo) if x.isdigit()}


def definir_modelo(empresa_id, modelo_id, comp):
    """Troca o modelo da empresa da competência `comp` em diante (anteriores não mudam)."""
    if modelo_da_empresa(empresa_id, comp) == modelo_id:
        return False
    db().execute("DELETE FROM empresa_modelo WHERE empresa_id=? AND desde>=?", (empresa_id, comp))
    db().execute("INSERT INTO empresa_modelo(empresa_id, modelo_id, desde) VALUES(?,?,?)", (empresa_id, modelo_id, comp))
    return True


def nome_modelo(mid):
    r = db().execute("SELECT nome FROM checklist_modelos WHERE id=?", (mid,)).fetchone()
    return r[0] if r else "?"


def modelos_para_empresa(atual):
    """Modelos ativos + o modelo atual da empresa (mesmo desativado), para o select não trocar sozinho para o Padrão."""
    return [m for m in modelos_checklist(False) if m["ativo"] or m["id"] == atual]


def modelos_checklist(so_ativos=True):
    return db().execute("SELECT * FROM checklist_modelos" + (" WHERE ativo=1" if so_ativos else "") +
                        " ORDER BY id").fetchall()


def itens_empresa(empresa_id, comp):
    return db().execute(f"SELECT ci.* FROM checklist_itens ci WHERE {aplica(':e', ':c')} ORDER BY ci.ordem, ci.id",
                        {"e": empresa_id, "c": comp}).fetchall()


def itens_modelo(comp, modelo=None):
    """Itens do modelo `modelo` (None = de todos os modelos, para o lote)."""
    sql = (f"SELECT ci.*, cm.nome AS modelo_nome FROM checklist_itens ci LEFT JOIN checklist_modelos cm "
           f"ON cm.id=COALESCE(ci.modelo_id, 1) WHERE ci.ativo=1 AND ci.empresa_id IS NULL AND {vigente('ci', ':c')}")
    args = {"c": comp}
    if modelo is not None:
        sql += " AND COALESCE(ci.modelo_id, 1)=:m"
        args["m"] = modelo
    return db().execute(sql + " ORDER BY COALESCE(ci.modelo_id, 1), ci.ordem, ci.id", args).fetchall()


def encerrar_item(it, comp):
    """Item deixa de valer a partir de `comp`; competências anteriores não mudam."""
    if it["desde"] and it["desde"] >= comp:
        db().execute("UPDATE checklist_itens SET ativo=0 WHERE id=?", (it["id"],))
    else:
        db().execute("UPDATE checklist_itens SET ate=? WHERE id=?", (comp, it["id"]))


def mover_marcacoes(de_id, para_id, comp, empresa_id=None):
    """Leva as marcações já feitas da competência `comp` em diante para a nova versão do item."""
    sql = ("UPDATE tarefa_itens SET item_id=? WHERE item_id=? AND tarefa_id IN "
           "(SELECT id FROM tarefas WHERE competencia>=?")
    args = [para_id, de_id, comp]
    if empresa_id:
        sql += " AND empresa_id=?"
        args.append(empresa_id)
    db().execute(sql + ")", args)


def nova_versao_item(it, comp, descricao, grupo):
    """Altera texto/grupo de um item valendo de `comp` em diante. Devolve o id vigente."""
    if it["desde"] and it["desde"] >= comp:
        db().execute("UPDATE checklist_itens SET descricao=?, grupo=? WHERE id=?", (descricao, grupo, it["id"]))
        return it["id"]
    db().execute("UPDATE checklist_itens SET ate=? WHERE id=?", (comp, it["id"]))
    novo = db().execute(
        "INSERT INTO checklist_itens(ordem, grupo, descricao, ativo, empresa_id, desde, ate, origem_id, modelo_id, "
        "obrigacao, link, link_texto) VALUES(?,?,?,1,?,?,?,?,?,?,?,?)",
        (it["ordem"], grupo, descricao, it["empresa_id"], comp, it["ate"], it["id"], it["modelo_id"],
         it["obrigacao"], it["link"], it["link_texto"])).lastrowid
    mover_marcacoes(it["id"], novo, comp)
    # empresas que tinham removido o item antigo continuam sem a versão nova
    for o in db().execute(f"SELECT * FROM empresa_item_oculto o WHERE item_id=? AND (o.ate IS NULL OR o.ate>?)",
                          (it["id"], comp)).fetchall():
        db().execute("INSERT INTO empresa_item_oculto(empresa_id, item_id, desde, ate, tipo, usuario_id, criado_em) "
                     "VALUES(?,?,?,?,?,?,?)", (o["empresa_id"], novo, max(o["desde"] or comp, comp), o["ate"],
                                               o["tipo"], o["usuario_id"], o["criado_em"]))
    return novo


def ocultar_item(empresa_id, item_id, comp, tipo="removido"):
    db().execute("INSERT INTO empresa_item_oculto(empresa_id, item_id, desde, tipo, usuario_id, criado_em) "
                 "VALUES(?,?,?,?,?,?)", (empresa_id, item_id, comp, tipo, g.user["id"], agora()))


def consulta_tarefas(comp, usuario_id=None, status=None, busca=None, ids=None):
    sql = f"""
    SELECT e.id AS empresa_id, e.codigo, e.nome, e.cnpj, e.regime,
           t.id AS tarefa_id, t.status, t.iniciado_em, t.finalizado_em, t.tempo_acumulado, t.reaberto_em,
           t.competencia,
           ui.nome AS iniciado_por_nome, uf.nome AS finalizado_por_nome,
           (SELECT COUNT(*) FROM tarefa_itens ti JOIN checklist_itens ci ON ci.id=ti.item_id
              WHERE ti.tarefa_id=t.id AND ti.status IN ('ok','na') AND {aplica('e.id', 't.competencia')}) AS feitos,
           (SELECT COUNT(*) FROM checklist_itens ci WHERE {aplica('e.id', 't.competencia')}) AS n_itens,
           (SELECT GROUP_CONCAT(u.nome, ', ') FROM usuario_empresa ue JOIN usuarios u ON u.id=ue.usuario_id
              WHERE ue.empresa_id=e.id AND u.ativo=1) AS responsaveis,
           (SELECT GROUP_CONCAT(ud.nome || ' para ' || up.nome, ', ') FROM emprestimos em
              JOIN usuarios ud ON ud.id=em.dono_id JOIN usuarios up ON up.id=em.para_id
              WHERE em.empresa_id=e.id AND em.status='ativo' AND t.competencia BETWEEN em.comp_ini AND em.comp_fim)
              AS emprestimo
    FROM empresas e
    JOIN tarefas t ON t.empresa_id=e.id AND t.competencia=?
    LEFT JOIN usuarios ui ON ui.id=t.iniciado_por
    LEFT JOIN usuarios uf ON uf.id=t.finalizado_por
    WHERE e.ativa=1"""
    args = [comp]
    if usuario_id:
        sql += " AND " + sql_minhas("e.id", "t.competencia", usuario_id)
    if status == "pendentes":
        sql += " AND t.status<>'concluida'"
    elif status in STATUS_TAREFA:
        sql += " AND t.status=?"
        args.append(status)
    if busca:
        sql += " AND (e.nome LIKE ? OR e.codigo LIKE ? OR e.cnpj LIKE ?)"
        args += [f"%{busca}%"] * 3
    if ids is not None:
        ids = [int(i) for i in ids] or [0]
        sql += f" AND e.id IN ({','.join('?' * len(ids))})"
        args += ids
    sql += " ORDER BY CAST(e.codigo AS INTEGER), e.codigo, e.nome"
    return db().execute(sql, args).fetchall()


def resumo(tarefas):
    total = len(tarefas)
    concl = sum(1 for t in tarefas if t["status"] == "concluida")
    andam = sum(1 for t in tarefas if t["status"] == "andamento")
    nao = total - concl - andam
    pend = total - concl
    tempos = [tempo_seg(t) for t in tarefas if t["status"] == "concluida" and t["iniciado_em"]]
    itens = sum((t["n_itens"] or 0) for t in tarefas)
    feitos = sum((t["n_itens"] or 0) if t["status"] == "concluida" else min(t["feitos"] or 0, t["n_itens"] or 0)
                 for t in tarefas)
    return {
        "total": total, "concluidas": concl, "andamento": andam, "nao_iniciadas": nao, "pendentes": pend,
        "pct_pendentes": round(pend * 100 / total, 1) if total else 0,
        "pct_concluidas": round(concl * 100 / total, 1) if total else 0,
        "tempo_medio": fmt_dur(sum(tempos) // len(tempos)) if tempos else "",
        "tempo_medio_seg": sum(tempos) // len(tempos) if tempos else 0,
        "itens_feitos": feitos, "itens_total": itens,
        "pct_checklist": round(feitos * 100 / itens, 1) if itens else 0,
    }


# --------------------------------------------------------------------------
# Telas principais
# --------------------------------------------------------------------------
FAIXAS_TEMPO = [("até 15min", 15 * 60), ("15 a 30min", 30 * 60), ("30min a 1h", 3600), ("1 a 2h", 7200),
                ("2 a 4h", 4 * 3600), ("mais de 4h", None)]


def faixas_progresso(tarefas):
    """Empresas em andamento por quanto do checklist já foi feito (0-25%, 25-50%, 50-75%, 75-100%)."""
    out = [0, 0, 0, 0]
    for t in tarefas:
        if t["status"] == "andamento":
            p = (t["feitos"] or 0) / t["n_itens"] if t["n_itens"] else 0
            out[min(3, int(p * 4))] += 1
    return out


def historico_fechamento(comp, usuario_id=None, n=6):
    """v1.16: para os gráficos do início, as últimas `n` competências (até a atual): empresas, concluídas,
    tempo médio e quantas empresas fecharam em cada faixa de tempo. Não cria competências."""
    comps = [comp_mais(comp, -i) for i in range(n - 1, -1, -1)]
    sql = ("SELECT t.empresa_id, t.competencia, t.status, t.iniciado_em, t.finalizado_em, t.tempo_acumulado, "
           "t.reaberto_em FROM tarefas t JOIN empresas e ON e.id=t.empresa_id WHERE e.ativa=1 "
           f"AND t.competencia IN ({','.join('?' * len(comps))})")
    args = list(comps)
    if usuario_id:
        sql += " AND " + sql_minhas("t.empresa_id", "t.competencia", usuario_id)
    por = {c: [] for c in comps}
    for t in db().execute(sql, args):
        por[t["competencia"]].append(t)
    out = []
    for c in comps:
        ts = por[c]
        concl = [t for t in ts if t["status"] == "concluida"]
        tempos = [x for x in (tempo_seg(t) for t in concl if t["iniciado_em"]) if x]
        faixas = [0] * len(FAIXAS_TEMPO)
        for x in tempos:
            for i, (_, lim) in enumerate(FAIXAS_TEMPO):
                if lim is None or x <= lim:
                    faixas[i] += 1
                    break
        out.append({"comp": c, "rot": fmt_comp(c), "total": len(ts), "concluidas": len(concl),
                    "nao_iniciadas": sum(1 for t in ts if t["status"] == "pendente"),
                     "pct": round(len(concl) * 100 / len(ts), 1) if ts else 0,
                     "tempo_medio_seg": sum(tempos) // len(tempos) if tempos else 0,
                     "tempo_medio": fmt_dur(sum(tempos) // len(tempos)) if tempos else "", "faixas": faixas,
                     "com_tempo": len(tempos)})
    return out


@app.route("/")
@login_required
def dashboard():
    comp = comp_atual()
    ensure_tarefas(comp)
    minhas = consulta_tarefas(comp, usuario_id=g.user["id"])
    ctx = {"r": resumo(minhas), "proximas": [t for t in minhas if t["status"] != "concluida"][:12]}
    ctx["pedidos"] = pedidos_para_mim() if pode("reabrir") else []
    ctx["retro"] = retroativas_para_mim()
    if pode("ver_todas"):
        todas = consulta_tarefas(comp)
        ctx["geral"] = resumo(todas)
        por_usuario = []
        for u in db().execute("SELECT * FROM usuarios WHERE ativo=1 ORDER BY nome").fetchall():
            tu = consulta_tarefas(comp, usuario_id=u["id"])
            if tu or u["perfil"] == "usuario":
                por_usuario.append((u, resumo(tu)))
        ctx["por_usuario"] = por_usuario
        sem_resp = db().execute(
            "SELECT COUNT(*) FROM empresas e WHERE ativa=1 AND NOT EXISTS "
            "(SELECT 1 FROM usuario_empresa ue JOIN usuarios u ON u.id=ue.usuario_id "
            " WHERE ue.empresa_id=e.id AND u.ativo=1)").fetchone()[0]
        ctx["sem_resp"] = sem_resp
        ctx["ultimos_logs"] = [] if not pode("ver_logs") else db().execute(
            "SELECT l.*, u.nome AS usuario, e.nome AS empresa FROM logs l "
            "LEFT JOIN usuarios u ON u.id=l.usuario_id LEFT JOIN empresas e ON e.id=l.empresa_id "
            "ORDER BY l.id DESC LIMIT 15").fetchall()
    # tabela por empresa (todas para quem vê todas; senão as minhas), na ordem escolhida pelo usuário
    ordem = ordem_escolhida("inicio")
    base_tab = consulta_tarefas(comp) if pode("ver_todas") else minhas
    ctx["controle"] = ordena(linhas_controle(base_tab), ordem, chave=lambda x: x["t"])
    ctx["ordem"], ctx["ordens"], ctx["ORDENS_FIXAS"] = ordem, minhas_ordens(), ORDENS_FIXAS
    # dados dos gráficos que abrem ao clicar nos cartões
    graf = {"meu": ctx["r"], "minhas": [
        {"id": t["empresa_id"], "nome": t["nome"], "status": t["status"], "seg": tempo_seg(t) or 0, "tempo": f_dur(t),
         "feitos": t["feitos"], "itens": t["n_itens"]} for t in minhas]}
    graf["hist_meu"] = historico_fechamento(comp, g.user["id"])
    graf["prog_meu"] = faixas_progresso(minhas)
    if ctx.get("geral"):
        graf["geral"] = ctx["geral"]
        graf["equipe"] = [dict(ru, nome=u["nome"], id=u["id"]) for u, ru in ctx["por_usuario"]]
        graf["hist_geral"] = historico_fechamento(comp, None)
        graf["prog_geral"] = faixas_progresso(todas)
    graf["faixas"] = [f[0] for f in FAIXAS_TEMPO]
    ctx["graficos"] = graf
    return render_template("dashboard.html", **ctx)


# --------------------------------------------------------------------------
# Controle por empresa (início): e-mail, WhatsApp, observação e ordens salvas por usuário
# --------------------------------------------------------------------------
ORDENS_FIXAS = {"codigo": "Código", "alfabetica": "Alfabética (A-Z)", "fechamento": "Ordem de fechamento",
                "pendentes": "Pendentes primeiro"}


def controle_da_tarefa(t):
    """WhatsApp e observação da competência. Sem observação própria, herda a da competência anterior
    (alterar aqui não muda a anterior)."""
    r = db().execute("SELECT * FROM tarefa_controle WHERE tarefa_id=?", (t["id"],)).fetchone()
    obs, herdada = (r["obs"] if r else None), False
    if obs is None:
        ant = db().execute("SELECT tc.obs FROM tarefa_controle tc JOIN tarefas tt ON tt.id=tc.tarefa_id "
                           "WHERE tt.empresa_id=? AND tt.competencia<? AND tc.obs IS NOT NULL "
                           "ORDER BY tt.competencia DESC LIMIT 1", (t["empresa_id"], t["competencia"])).fetchone()
        obs, herdada = (ant[0] if ant else ""), bool(ant and ant[0])
    return {"whats": bool(r and r["whats"]), "whats_em": r["whats_em"] if r else None, "obs": obs or "",
            "obs_herdada": herdada}


def linhas_controle(tarefas):
    ids = [t["tarefa_id"] for t in tarefas] or [0]
    marc = ",".join("?" * len(ids))
    enviados = {r[0]: r[1] for r in db().execute(
        f"SELECT tarefa_id, MAX(enviado_em) FROM emails WHERE status='enviado' AND tarefa_id IN ({marc}) "
        "GROUP BY tarefa_id", ids)}
    rasc = {r[0] for r in db().execute(
        f"SELECT tarefa_id FROM emails WHERE status<>'enviado' AND tarefa_id IN ({marc})", ids)}
    emps = {r["id"]: r for r in db().execute("SELECT id, cidade, uf, sem_email, email FROM empresas")}
    out = []
    for t in tarefas:
        tr = db().execute("SELECT * FROM tarefas WHERE id=?", (t["tarefa_id"],)).fetchone()
        e = emps.get(t["empresa_id"])
        out.append({"t": t, "e": e, "c": controle_da_tarefa(tr), "enviado": enviados.get(t["tarefa_id"]),
                    "rascunho": t["tarefa_id"] in rasc})
    return out


def pref(chave, padrao=""):
    r = db().execute("SELECT valor FROM usuario_pref WHERE usuario_id=? AND chave=?", (g.user["id"], chave)).fetchone()
    return r[0] if r else padrao


def set_pref(chave, valor):
    db().execute("INSERT INTO usuario_pref(usuario_id, chave, valor) VALUES(?,?,?) ON CONFLICT(usuario_id, chave) "
                 "DO UPDATE SET valor=excluded.valor", (g.user["id"], chave, valor))


def minhas_ordens():
    return db().execute("SELECT * FROM usuario_ordens WHERE usuario_id=? ORDER BY nome", (g.user["id"],)).fetchall()


def ordena(linhas, ordem, chave=lambda x: x):
    """Ordena tarefas (ou linhas com a tarefa em chave(x)) pela ordem escolhida pelo usuário."""
    def t(x):
        return chave(x)
    if ordem == "alfabetica":
        return sorted(linhas, key=lambda x: (t(x)["nome"] or "").lower())
    if ordem == "fechamento":  # concluídas pela data de fechamento, depois as abertas
        return sorted(linhas, key=lambda x: (t(x)["finalizado_em"] is None, t(x)["finalizado_em"] or "",
                                             (t(x)["nome"] or "").lower()))
    if ordem == "pendentes":
        peso = {"andamento": 0, "pendente": 1, "concluida": 2}
        return sorted(linhas, key=lambda x: (peso.get(t(x)["status"], 3), (t(x)["nome"] or "").lower()))
    if ordem.startswith("ordem:") and ordem[6:].isdigit():
        r = db().execute("SELECT empresas FROM usuario_ordens WHERE id=? AND usuario_id=?",
                         (int(ordem[6:]), g.user["id"])).fetchone()
        if r:
            pos = {int(e): i for i, e in enumerate(json.loads(r[0] or "[]"))}
            return sorted(linhas, key=lambda x: (pos.get(t(x)["empresa_id"], 10 ** 6), (t(x)["nome"] or "").lower()))
    return list(linhas)  # código (padrão da consulta)


def ordem_escolhida(tela):
    """Ordem da tela (inicio/empresas): ?ordem=... muda e fica salva só para este usuário."""
    o = request.args.get("ordem")
    if o is not None and (o in ORDENS_FIXAS or re.fullmatch(r"ordem:\d+", o)):
        set_pref(f"ordem_{tela}", o)
        db().commit()
        return o
    return pref(f"ordem_{tela}", "codigo")


@app.route("/empresa/<int:empresa_id>/controle", methods=["POST"])
@login_required
def controle(empresa_id):
    """Salva na hora (início): WhatsApp avisado, observação e "sem e-mail para esta empresa"."""
    if not pode_acessar(empresa_id):
        abort(403)
    t = get_tarefa(empresa_id, comp_atual())
    campo = request.form.get("campo", "")
    valor = request.form.get("valor", "")
    db().execute("INSERT OR IGNORE INTO tarefa_controle(tarefa_id) VALUES(?)", (t["id"],))
    if campo == "whats":
        marcado = 1 if valor == "1" else 0
        db().execute("UPDATE tarefa_controle SET whats=?, whats_em=?, whats_por=? WHERE tarefa_id=?",
                     (marcado, agora() if marcado else None, g.user["id"] if marcado else None, t["id"]))
        log("Avisou cliente no WhatsApp" if marcado else "Desmarcou aviso no WhatsApp", empresa_id, t["competencia"])
    elif campo == "obs":
        db().execute("UPDATE tarefa_controle SET obs=?, obs_em=?, obs_por=? WHERE tarefa_id=?",
                     (valor.strip(), agora(), g.user["id"], t["id"]))
        log("Alterou observação da empresa", empresa_id, t["competencia"], valor.strip() or "(vazia)")
    elif campo == "sem_email":
        db().execute("UPDATE empresas SET sem_email=? WHERE id=?", (1 if valor == "1" else 0, empresa_id))
        log("Marcou empresa sem e-mail" if valor == "1" else "Desmarcou empresa sem e-mail", empresa_id)
    else:
        abort(400)
    db().commit()
    return {"ok": True}


@app.route("/ordens", methods=["POST"])
@login_required
def ordens():
    """Ordens de empresas salvas pelo usuário (só dele): criar, atualizar, renomear, excluir."""
    acao = request.form.get("acao", "")
    oid = request.form.get("id", "")
    tela = request.form.get("tela", "inicio")
    tela = tela if tela in ("inicio", "empresas") else "inicio"
    atual = db().execute("SELECT * FROM usuario_ordens WHERE id=? AND usuario_id=?",
                         (int(oid), g.user["id"])).fetchone() if oid.isdigit() else None
    ids = [int(x) for x in request.form.get("empresas", "").split(",") if x.strip().isdigit()]
    nome = request.form.get("nome", "").strip()[:60]
    if acao == "salvar" and nome:
        if atual is None:
            novo = db().execute("INSERT INTO usuario_ordens(usuario_id, nome, empresas) VALUES(?,?,?)",
                                (g.user["id"], nome, json.dumps(ids))).lastrowid
            set_pref(f"ordem_{tela}", f"ordem:{novo}")
            flash(f'Ordem "{nome}" salva.', "ok")
        else:
            db().execute("UPDATE usuario_ordens SET nome=?, empresas=? WHERE id=?", (nome, json.dumps(ids), atual["id"]))
            flash(f'Ordem "{nome}" atualizada.', "ok")
    elif acao == "renomear" and atual is not None and nome:
        db().execute("UPDATE usuario_ordens SET nome=? WHERE id=?", (nome, atual["id"]))
        flash(f'Ordem renomeada para "{nome}".', "ok")
    elif acao == "excluir" and atual is not None:
        db().execute("DELETE FROM usuario_ordens WHERE id=?", (atual["id"],))
        db().execute("UPDATE usuario_pref SET valor='codigo' WHERE usuario_id=? AND valor=?",
                     (g.user["id"], f"ordem:{atual['id']}"))
        flash(f'Ordem "{atual["nome"]}" excluída.', "ok")
    db().commit()
    return redirect(interno(request.form.get("voltar"), url_for("dashboard")))


@app.route("/empresas")
@login_required
def empresas():
    comp = comp_atual()
    ensure_tarefas(comp)
    status = request.args.get("status", "")
    busca = request.args.get("q", "").strip()
    uid = g.user["id"]
    filtro_usuario = None
    if pode("ver_todas"):
        fu = request.args.get("usuario", "")
        filtro_usuario = int(fu) if fu.isdigit() else None
        uid = filtro_usuario
    tarefas = consulta_tarefas(comp, usuario_id=uid, status=status, busca=busca)
    ordem = ordem_escolhida("empresas")
    tarefas = ordena(tarefas, ordem)
    if request.args.get("csv"):
        return csv_response(
            f"empresas_{comp}.csv",
            ["Código", "Empresa", "CNPJ", "Regime", "Responsáveis", "Status", "Itens feitos", "Início",
             "Iniciado por", "Fim", "Finalizado por", "Tempo"],
            [[t["codigo"], t["nome"], t["cnpj"], t["regime"], t["responsaveis"], STATUS_TAREFA[t["status"]],
              f"{t['feitos']}/{t['n_itens']}", f_dt(t["iniciado_em"]), t["iniciado_por_nome"],
              f_dt(t["finalizado_em"]), t["finalizado_por_nome"], f_dur(t)] for t in tarefas])
    usuarios = (db().execute("SELECT * FROM usuarios WHERE ativo=1 ORDER BY nome").fetchall()
                if pode("ver_todas") or pode("usuarios") else [])
    return render_template("empresas.html", tarefas=tarefas, status=status, busca=busca, usuarios=usuarios,
                           ordem=ordem, ordens=minhas_ordens(), ORDENS_FIXAS=ORDENS_FIXAS,
                           filtro_usuario=filtro_usuario, itens=itens_modelo(comp), r=resumo(tarefas),
                           usuarios_emp=db().execute("SELECT id, nome FROM usuarios WHERE ativo=1 AND apagado=0 "
                                                     "ORDER BY nome").fetchall())


@app.route("/todas-empresas")
@login_required
def todas_empresas():
    """v1.16: todas as empresas do escritório para qualquer usuário (só leitura), com o responsável e as
    observações gerais."""
    q = request.args.get("q", "").strip()
    mostrar = request.args.get("mostrar", "ativas")
    sql = ("SELECT e.*, (SELECT GROUP_CONCAT(u.nome, ', ') FROM usuario_empresa ue JOIN usuarios u "
           "ON u.id=ue.usuario_id WHERE ue.empresa_id=e.id AND u.ativo=1) AS responsaveis, "
           "(SELECT COUNT(*) FROM empresa_obs o WHERE o.empresa_id=e.id) AS n_obs, "
           "(SELECT o.texto FROM empresa_obs o WHERE o.empresa_id=e.id ORDER BY o.id DESC LIMIT 1) AS ultima_obs "
           "FROM empresas e WHERE 1=1")
    args = []
    if mostrar == "ativas":
        sql += " AND e.ativa=1"
    elif mostrar == "inativas":
        sql += " AND e.ativa=0"
    elif mostrar == "com_obs":
        sql += " AND EXISTS (SELECT 1 FROM empresa_obs o WHERE o.empresa_id=e.id)"
    if q:
        sql += " AND (e.nome LIKE ? OR e.codigo LIKE ? OR e.cnpj LIKE ? OR e.cidade LIKE ?)"
        args += [f"%{q}%"] * 4
    rows = db().execute(sql + " ORDER BY CAST(e.codigo AS INTEGER), e.codigo, e.nome", args).fetchall()
    return render_template("todas_empresas.html", rows=rows, q=q, mostrar=mostrar)


@app.route("/todas-empresas/<int:eid>", methods=["GET", "POST"])
@login_required
def empresa_ver(eid):
    e = db().execute("SELECT e.*, (SELECT GROUP_CONCAT(u.nome, ', ') FROM usuario_empresa ue JOIN usuarios u "
                     "ON u.id=ue.usuario_id WHERE ue.empresa_id=e.id AND u.ativo=1) AS responsaveis "
                     "FROM empresas e WHERE e.id=?", (eid,)).fetchone()
    if e is None:
        abort(404)
    if request.method == "POST":
        acao = request.form.get("acao")
        if acao == "obs_nova":
            texto = request.form.get("texto", "").strip()
            if texto:
                db().execute("INSERT INTO empresa_obs(empresa_id, texto, usuario_id, criado_em) VALUES(?,?,?,?)",
                             (eid, texto[:4000], g.user["id"], agora()))
                log("Adicionou observação da empresa", eid, detalhe=texto[:300])
        elif acao == "obs_apagar":
            oid = request.form.get("obs_id", "")
            o = db().execute("SELECT * FROM empresa_obs WHERE id=? AND empresa_id=?",
                             (int(oid) if oid.isdigit() else 0, eid)).fetchone()
            if o is not None:
                db().execute("DELETE FROM empresa_obs WHERE id=?", (o["id"],))
                log("Apagou observação da empresa", eid, detalhe=o["texto"][:300])
        db().commit()
        return redirect(url_for("empresa_ver", eid=eid) + "#obs")
    obs = db().execute("SELECT o.*, u.nome AS autor FROM empresa_obs o LEFT JOIN usuarios u ON u.id=o.usuario_id "
                       "WHERE o.empresa_id=? ORDER BY o.id DESC", (eid,)).fetchall()
    t = db().execute("SELECT * FROM tarefas WHERE empresa_id=? AND competencia=?", (eid, comp_atual())).fetchone()
    return render_template("empresa_ver.html", e=e, obs=obs, t=t, obrigacoes=obrigacoes_da_empresa(eid),
                           modelo=nome_modelo(modelo_da_empresa(eid, comp_atual())), anexos_e=anexos_de(e),
                           ANEXOS=simples.ANEXOS)


def get_tarefa(empresa_id, comp):
    ensure_tarefas(comp)
    t = db().execute("SELECT * FROM tarefas WHERE empresa_id=? AND competencia=?", (empresa_id, comp)).fetchone()
    if t is None:  # empresa inativa
        db().execute("INSERT OR IGNORE INTO tarefas(empresa_id, competencia) VALUES(?,?)", (empresa_id, comp))
        t = db().execute("SELECT * FROM tarefas WHERE empresa_id=? AND competencia=?", (empresa_id, comp)).fetchone()
    return t


def iniciar(t):
    if t["status"] == "pendente":
        db().execute("UPDATE tarefas SET status='andamento', iniciado_em=?, iniciado_por=?, tempo_acumulado=0, "
                     "reaberto_em=NULL WHERE id=?", (agora(), g.user["id"], t["id"]))
        log("Iniciou empresa", t["empresa_id"], t["competencia"])
        return True
    return False


def itens_pendentes(t):
    return db().execute(
        "SELECT COUNT(*) FROM checklist_itens ci LEFT JOIN tarefa_itens ti ON ti.item_id=ci.id AND ti.tarefa_id=:t "
        f"WHERE {aplica(':e', ':c')} AND COALESCE(ti.status,'pendente')='pendente'",
        {"t": t["id"], "e": t["empresa_id"], "c": t["competencia"]}).fetchone()[0]


def finalizar(t):
    if t["status"] == "concluida":
        return "ja"
    if itens_pendentes(t):
        return "pendente"
    inicio = t["iniciado_em"] or agora()
    periodo = seg_ativos(t["empresa_id"], t["competencia"], t["reaberto_em"] or inicio, agora())
    total = (t["tempo_acumulado"] or 0) + periodo if t["tempo_acumulado"] is not None or t["reaberto_em"] \
        else periodo
    db().execute("UPDATE tarefas SET status='concluida', iniciado_em=?, iniciado_por=COALESCE(iniciado_por, ?), "
                 "finalizado_em=?, finalizado_por=?, tempo_acumulado=?, reaberto_em=NULL WHERE id=?",
                 (inicio, g.user["id"], agora(), g.user["id"], total, t["id"]))
    log("Finalizou empresa", t["empresa_id"], t["competencia"],
        f"Tempo: {fmt_dur(total)}" + (f" (reaberta: +{fmt_dur(periodo)})" if t["reaberto_em"] else ""))
    return "ok"


def reabrir(t, motivo=""):
    if t["status"] != "concluida":
        return False
    acum = tempo_seg(t) or 0
    db().execute("UPDATE tarefas SET status='andamento', finalizado_em=NULL, finalizado_por=NULL, "
                 "tempo_acumulado=?, reaberto_em=? WHERE id=?", (acum, agora(), t["id"]))
    log("Reabriu empresa", t["empresa_id"], t["competencia"], motivo or None)
    # rascunhos não enviados saem (serão gerados de novo ao finalizar); enviados ficam e geram aviso
    apagados = db().execute("DELETE FROM emails WHERE tarefa_id=? AND status<>'enviado'", (t["id"],)).rowcount
    if apagados:
        log("Excluiu rascunho de e-mail na reabertura", t["empresa_id"], t["competencia"], f"{apagados} rascunho(s)")
    return True


def marcar_item(t, item, status, obs=None):
    atual = db().execute("SELECT * FROM tarefa_itens WHERE tarefa_id=? AND item_id=?",
                         (t["id"], item["id"])).fetchone()
    st_atual = atual["status"] if atual else "pendente"
    obs_atual = (atual["obs"] if atual else "") or ""
    if obs is None:
        obs = obs_atual
    if st_atual == status and obs_atual == obs:
        return False
    db().execute(
        "INSERT INTO tarefa_itens(tarefa_id, item_id, status, obs, usuario_id, atualizado_em) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(tarefa_id, item_id) DO UPDATE SET status=excluded.status, obs=excluded.obs, "
        "usuario_id=excluded.usuario_id, atualizado_em=excluded.atualizado_em",
        (t["id"], item["id"], status, obs, g.user["id"], agora()))
    return True


@app.route("/empresa/<int:empresa_id>", methods=["GET", "POST"])
@login_required
def tarefa(empresa_id):
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if emp is None:
        abort(404)
    if not pode_acessar(empresa_id):
        abort(403)
    comp = comp_atual()
    t = get_tarefa(empresa_id, comp)
    itens = itens_empresa(empresa_id, comp)

    if request.method == "POST":
        acao = request.form.get("acao", "finalizar")
        if acao == "iniciar":
            iniciar(t)
        elif acao == "reabrir":
            if not pode("reabrir"):
                abort(403)
            if reabrir(t, request.form.get("motivo", "").strip()):
                resolver_pedidos_da_tarefa(t, "aprovado", "Reaberta diretamente")
        else:
            if t["status"] == "concluida":
                flash("Empresa já concluída nesta competência. Reabra para alterar.", "erro")
                return redirect(url_for("tarefa", empresa_id=empresa_id))
            alterados = []
            for it in itens:
                st = request.form.get(f"st_{it['id']}", "pendente")
                if st not in STATUS_ITEM:
                    st = "pendente"
                obs = request.form.get(f"obs_{it['id']}", "").strip()
                orig = request.form.get(f"orig_{it['id']}")
                if orig is not None and orig == st and request.form.get(f"origobs_{it['id']}", "").strip() == obs:
                    continue  # não mexeu neste item: não desfaz o que outra pessoa marcou enquanto a página estava aberta
                if marcar_item(t, it, st, obs):
                    alterados.append(f"{it['descricao']}: {STATUS_ITEM[st]}" + (f" ({obs})" if obs else ""))
            if alterados:
                iniciar(t)
                log("Atualizou checklist", empresa_id, comp, "; ".join(alterados))
            if acao == "finalizar":
                t = db().execute("SELECT * FROM tarefas WHERE id=?", (t["id"],)).fetchone()
                res = finalizar(t)
                if res == "pendente":
                    flash("Ainda há itens pendentes. Marque todos como Feito ou Não se aplica para finalizar.", "erro")
                elif res == "ok":
                    flash(f"{emp['nome']} finalizada.", "ok")
                    t = db().execute("SELECT * FROM tarefas WHERE id=?", (t["id"],)).fetchone()
                    motivo = motivo_sem_rascunho(t, emp) if cfg_email()["email_auto"] == "1" else None
                    if motivo:
                        log("Rascunho não gerado", empresa_id, comp, motivo)
                        flash(f"E-mail não gerado: {motivo}." + (
                            "" if matriz_de(emp) else
                            " Se precisar avisar o cliente, use o botão \"Gerar rascunho de e-mail\"."), "ok")
                    elif cfg_email()["email_auto"] == "1":
                        eid = rascunho_direto(t, emp)
                        db().commit()
                        flash("Rascunho do e-mail gerado pelos impostos marcados no checklist.", "ok")
                        return redirect(url_for("email_editar", eid=eid))
        db().commit()
        return redirect(url_for("tarefa", empresa_id=empresa_id))

    marcados = {r["item_id"]: r for r in db().execute(
        "SELECT ti.*, u.nome AS usuario FROM tarefa_itens ti LEFT JOIN usuarios u ON u.id=ti.usuario_id "
        "WHERE tarefa_id=?", (t["id"],)).fetchall()}
    t_full = consulta_tarefas(comp, ids=[empresa_id])
    hist = db().execute(
        "SELECT l.*, u.nome AS usuario FROM logs l LEFT JOIN usuarios u ON u.id=l.usuario_id "
        "WHERE l.empresa_id=? AND l.competencia=? ORDER BY l.id DESC LIMIT 50", (empresa_id, comp)).fetchall()
    removidos = db().execute(
        "SELECT ci.*, u.nome AS usuario, o.desde AS removido_desde FROM empresa_item_oculto o "
        "JOIN checklist_itens ci ON ci.id=o.item_id LEFT JOIN usuarios u ON u.id=o.usuario_id "
        f"WHERE o.empresa_id=:e AND o.tipo='removido' AND {vigente('o', ':c')} AND ci.ativo=1 "
        f"AND {vigente('ci', ':c')} ORDER BY ci.ordem", {"e": empresa_id, "c": comp}).fetchall()
    grupos = [r[0] for r in db().execute(
        "SELECT DISTINCT grupo FROM checklist_itens WHERE ativo=1 AND grupo<>'' ORDER BY grupo").fetchall()]
    pedidos = db().execute(
        "SELECT p.*, us.nome AS solicitante, ud.nome AS destinatario, ur.nome AS resolvido_por_nome "
        "FROM pedidos_reabertura p LEFT JOIN usuarios us ON us.id=p.solicitante_id "
        "LEFT JOIN usuarios ud ON ud.id=p.destinatario_id LEFT JOIN usuarios ur ON ur.id=p.resolvido_por "
        "WHERE p.tarefa_id=? ORDER BY p.id DESC", (t["id"],)).fetchall()
    if anexos_de(emp):
        aviso_fat = preenche_faturamento(emp, t)  # v1.19: faturamento já vem dos relatórios da pasta de notas
        if aviso_fat:
            flash(aviso_fat, "erro")
        painel = painel_simples(emp, t)
    elif precisa_anexo(emp):
        painel = {"sem_anexos": True}  # balão pede para marcar os anexos
    else:
        painel = None
    retro = retroativas_da_tarefa(t, emp)
    alerta = ""
    if t["status"] != "concluida":
        faltam = [r for r in retro if r["classe"] == "erro"]
        if faltam:
            alerta += (f"ATENÇÃO: {len(faltam)} NFS-e retroativa(s) não aparecem no relatório de NFS-e da pasta de notas "
                       f"(nota(s) {', '.join(r['numero'] for r in faltam[:10])}).\n\n")
        nt = painel.get("notas") if painel and not painel.get("sem_anexos") else None
        if nt and nt.get("tem_algum") and not nt.get("confere"):
            alerta += (f"ATENÇÃO: o faturamento informado não confere com os relatórios da pasta de notas "
                       f"(relatórios: R$ {f_brl(nt['total'])}).\n\n")
    partes_t = [r[0] for r in db().execute("SELECT nome FROM tarefa_condicoes WHERE tarefa_id=? ORDER BY nome",
                                           (t["id"],))]
    emails_t = db().execute("SELECT m.*, u.nome AS enviado_por_nome FROM emails m LEFT JOIN usuarios u "
                            "ON u.id=m.enviado_por WHERE m.tarefa_id=? ORDER BY m.id", (t["id"],)).fetchall()
    return render_template("tarefa.html", emp=emp, t=t, tf=t_full[0] if t_full else None, itens=itens, s=painel,
                           emprestimos_t=emprestimo_vigente(empresa_id, comp), trava_emp=trava_emprestimo(empresa_id, comp),
                           retro=retro, alerta_finalizar=alerta, proxima=proxima_do_grupo(emp),
                           matriz=matriz_de(emp), filiais=filiais_de(emp),
                           emails_t=emails_t, partes_t=partes_t,
                           marcados=marcados, hist=hist, removidos=removidos, grupos=grupos, pedidos=pedidos,
                           aprovadores=usuarios_com_permissao("reabrir", exceto=g.user["id"]),
                           pedido_aberto=any(p["status"] == "pendente" for p in pedidos))


@app.route("/empresa/<int:empresa_id>/marcar", methods=["POST"])
@login_required
def marcar(empresa_id):
    """Salvamento automático de um item (chamado pela tela ao clicar/editar)."""
    if not pode_acessar(empresa_id):
        abort(403)
    comp = comp_atual()
    t = get_tarefa(empresa_id, comp)
    if t["status"] == "concluida":
        return {"ok": False, "erro": "Empresa já concluída nesta competência. Reabra para alterar."}, 409
    iid = request.form.get("item_id", "")
    it = db().execute(f"SELECT ci.* FROM checklist_itens ci WHERE ci.id=:i AND {aplica(':e', ':c')}",
                      {"i": iid if iid.isdigit() else 0, "e": empresa_id, "c": comp}).fetchone()
    if it is None:
        return {"ok": False, "erro": "Item não encontrado. Recarregue a página."}, 404
    st = request.form.get("status", "pendente")
    if st not in STATUS_ITEM:
        st = "pendente"
    obs = request.form.get("obs", "").strip()
    iniciou = False
    if marcar_item(t, it, st, obs):
        iniciou = iniciar(t)
        log("Atualizou checklist", empresa_id, comp,
            f"{it['descricao']}: {STATUS_ITEM[st]}" + (f" ({obs})" if obs else ""))
    db().commit()
    tf = consulta_tarefas(comp, ids=[empresa_id])[0]
    return {"ok": True, "iniciou": iniciou, "usuario": g.user["nome"], "quando": f_dt(agora()),
            "feitos": tf["feitos"], "n_itens": tf["n_itens"]}


# --------------------------------------------------------------------------
# Simples Nacional: faturamento, RBT12 e alíquota
# --------------------------------------------------------------------------
def anexos_de(e):
    return [a for a in (e["anexos"] or "").split(",") if a in simples.ANEXOS]


def precisa_anexo(e):
    """Simples (ou regime em branco) sem anexo marcado: precisa ser parametrizada no cadastro."""
    reg = (e["regime"] or "").strip().lower()
    return not anexos_de(e) and (not reg or "simples" in reg)


def anexos_do_form():
    return ",".join(a for a in simples.ANEXOS if a in request.form.getlist("anexos"))


def comp_mais(c, n):
    a, m = int(c[:4]), int(c[5:7]) + n
    while m < 1:
        a, m = a - 1, m + 12
    while m > 12:
        a, m = a + 1, m - 12
    return f"{a:04d}-{m:02d}"


def num_br(s):
    """'1.234,56' / '1234.56' / 'R$ 1.234' -> float; vazio -> None."""
    s = (s or "").replace("R$", "").replace(" ", "").strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    v = float(s)
    if v < 0 or v > 1e12:
        raise ValueError
    return round(v, 2)


@app.template_filter("brl")
def f_brl(v):
    if v is None or not isinstance(v, (int, float)):  # v1.18.1: valor ausente/indefinido não derruba a tela
        return ""
    s = f"{v:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


@app.template_filter("fromjson")
def f_fromjson(s):
    try:
        return json.loads(s or "[]")
    except ValueError:
        return []


@app.template_filter("pct")
def f_pct(v):
    return "" if v is None else f"{v:.4f}".replace(".", ",") + "%"


def grupo_cnpj(emp):
    """v1.19: empresas ativas com a mesma raiz de CNPJ (8 primeiros dígitos), em ordem do número da filial.
    A primeira (a mais perto de 0001) é a matriz. Devolve [] se a empresa não tiver outra com a mesma raiz."""
    d = relatorios_mod.digitos(emp["cnpj"])
    if len(d) != 14:
        return []
    if "grupos_cnpj" not in g:
        g.grupos_cnpj = {}
        for e in db().execute("SELECT * FROM empresas WHERE ativa=1 ORDER BY id"):
            de = relatorios_mod.digitos(e["cnpj"])
            if len(de) == 14:
                g.grupos_cnpj.setdefault(de[:8], []).append(e)
    lst = list(g.grupos_cnpj.get(d[:8], []))
    if emp["id"] not in [e["id"] for e in lst]:
        lst.append(emp)
    if len(lst) < 2:
        return []
    return sorted(lst, key=lambda e: (relatorios_mod.digitos(e["cnpj"])[8:12], e["id"]))


def matriz_de(emp):
    """v1.19: a matriz da empresa, se ela for filial; senão None."""
    gr = grupo_cnpj(emp)
    return gr[0] if gr and gr[0]["id"] != emp["id"] else None


def filiais_de(emp):
    """v1.19: as filiais, se a empresa for a matriz de um grupo; senão []."""
    gr = grupo_cnpj(emp)
    return gr[1:] if gr and gr[0]["id"] == emp["id"] else []


def proxima_do_grupo(emp):
    """v1.19: botão Próximo da filial: da última filial até a matriz (0003 -> 0002 -> 0001)."""
    gr = grupo_cnpj(emp)
    ids = [e["id"] for e in gr]
    if not gr or ids[0] == emp["id"]:
        return None
    return gr[ids.index(emp["id"]) - 1]


ANEXOS_MERCADORIA = ("I", "II")
ANEXOS_SERVICO = ("III", "IV", "V")


def faturamento_pelos_relatorios(emp, anexos, n):
    """v1.19: como os valores dos relatórios entram nos campos de faturamento. Devolve {anexo: (interno, export.)}
    ou None quando não dá para saber em qual anexo vai cada parte (nunca adivinha)."""
    exp = bool(emp["exportacao"])
    merc = round((n.get("saidas") or 0) + (n.get("nfce") or 0), 2)
    serv = round((n.get("nfse") or 0) + (0 if exp else (n.get("exterior") or 0)), 2)
    ext = round(n.get("exterior") or 0, 2) if exp else 0
    if len(anexos) == 1:
        return {anexos[0]: (round(merc + serv, 2), ext)}
    out = {}
    am = [a for a in anexos if a in ANEXOS_MERCADORIA]
    asv = [a for a in anexos if a in ANEXOS_SERVICO]
    if merc:
        if len(am) != 1:
            return None
        out[am[0]] = (merc, 0)
    if serv or ext:
        if len(asv) != 1:
            return None
        i, x = out.get(asv[0], (0, 0))
        out[asv[0]] = (round(i + serv, 2), round(x + ext, 2))
    return out


def preenche_faturamento(emp, t):
    """v1.19: ao abrir o checklist, se ninguém informou o faturamento ainda, ele vem dos relatórios da pasta
    de notas. A pessoa pode mudar depois. Devolve um aviso (texto) quando não deu para preencher sozinho."""
    anexos = anexos_de(emp)
    if not anexos or t["status"] == "concluida":
        return ""
    if db().execute("SELECT 1 FROM faturamento WHERE tarefa_id=?", (t["id"],)).fetchone():
        return ""
    n = conferencia_notas(emp, t["competencia"])
    if not n or not n.get("tem_algum") or not (n.get("total") or 0):
        return ""
    dist = faturamento_pelos_relatorios(emp, anexos, n)
    if dist is None:
        return ("Faturamento não preenchido sozinho: a empresa tem mais de um anexo do mesmo tipo e não dá para "
                f"saber em qual vai cada nota. Relatórios: R$ {f_brl(n['total'])}. Informe por anexo.")
    for a in anexos:
        i, x = dist.get(a, (0, 0))
        db().execute("INSERT OR IGNORE INTO faturamento(tarefa_id, anexo, receita_interna, receita_exportacao, "
                     "usuario_id, atualizado_em) VALUES(?,?,?,?,?,?)", (t["id"], a, i, x, None, agora()))
    log("Faturamento preenchido pelos relatórios", emp["id"], t["competencia"],
        "; ".join(f"Anexo {a}: R$ {f_brl(dist.get(a, (0, 0))[0])}"
                  + (f" + exportação R$ {f_brl(dist.get(a, (0, 0))[1])}" if emp["exportacao"] else "")
                  for a in anexos))
    db().commit()
    return ""


def painel_simples(emp, t, com_notas=True):
    """Dados do balão lateral: faturamento do mês, RBT12 (automático, informado ou proporcional) e DAS.
    v1.19: na matriz de um grupo (mesma raiz de CNPJ), o faturamento, o RBT12 e o DAS somam as filiais."""
    anexos = anexos_de(emp)
    comp = t["competencia"]
    filiais = filiais_de(emp)
    matriz = matriz_de(emp)
    fat = {r["anexo"]: r for r in db().execute("SELECT * FROM faturamento WHERE tarefa_id=?", (t["id"],))
           if r["anexo"] in anexos}
    # anexos do cálculo: os da matriz + os das filiais (cada uma com os seus)
    anexos_calc = list(anexos)
    soma_fil, fil_info = {}, []
    for f in filiais:
        f_anexos = anexos_de(f)
        tf = db().execute("SELECT * FROM tarefas WHERE empresa_id=? AND competencia=?", (f["id"], comp)).fetchone()
        rows = [r for r in db().execute("SELECT * FROM faturamento WHERE tarefa_id=?", (tf["id"],))
                if r["anexo"] in f_anexos] if tf else []
        fi = sum((r["receita_interna"] or 0) for r in rows)
        fx = sum((r["receita_exportacao"] or 0) for r in rows) if emp["exportacao"] else 0
        for r in rows:
            si, sx = soma_fil.get(r["anexo"], (0, 0))
            soma_fil[r["anexo"]] = (si + (r["receita_interna"] or 0),
                                    sx + ((r["receita_exportacao"] or 0) if emp["exportacao"] else 0))
            if r["anexo"] not in anexos_calc:
                anexos_calc.append(r["anexo"])
        fil_info.append({"id": f["id"], "nome": f["nome"], "codigo": f["codigo"], "cnpj": f["cnpj"],
                         "status": tf["status"] if tf else "pendente", "informado": bool(rows),
                         "interno": round(fi, 2), "externo": round(fx, 2), "total": round(fi + fx, 2)})
    anexos_calc.sort(key=lambda a: list(simples.ANEXOS).index(a))
    own_int = sum((r["receita_interna"] or 0) for r in fat.values())
    own_ext = sum((r["receita_exportacao"] or 0) for r in fat.values()) if emp["exportacao"] else 0
    receita_int_mes = own_int + sum(v[0] for v in soma_fil.values())
    receita_ext_mes = own_ext + sum(v[1] for v in soma_fil.values())
    receita_mes = receita_int_mes + receita_ext_mes
    # RBT12 = só os 12 meses anteriores (em 12/2026: de 12/2025 a 11/2026), somando só os anexos marcados
    # hoje na empresa (v1.12: valor de anexo desmarcado fica guardado, mas não aparece nem soma).
    # v1.16: mercado interno e exportação separados, cada um com sua faixa e seus limites.
    # v1.19: na matriz, soma também os meses das filiais (cada uma com os anexos dela).
    meses = [comp_mais(comp, -i) for i in range(12, 0, -1)]
    tot_i, tot_x = {}, {}
    for e_ in [emp] + filiais:
        an = anexos_de(e_)
        if not an:
            continue
        marc = ",".join("?" * len(an))
        for r in db().execute(
                "SELECT t.competencia, SUM(COALESCE(f.receita_interna,0)), SUM(COALESCE(f.receita_exportacao,0)) "
                "FROM tarefas t JOIN faturamento f ON f.tarefa_id=t.id WHERE t.empresa_id=? AND t.competencia>=? "
                f"AND t.competencia<? AND f.anexo IN ({marc}) GROUP BY t.competencia",
                [e_["id"], meses[0], comp] + an):
            tot_i[r[0]] = tot_i.get(r[0], 0) + (r[1] or 0)
            tot_x[r[0]] = tot_x.get(r[0], 0) + ((r[2] or 0) if emp["exportacao"] else 0)
    historico = [{"comp": m, "valor": (tot_i[m] + tot_x[m]) if m in tot_i else None,
                  "interno": tot_i.get(m), "externo": tot_x.get(m)} for m in meses]
    n_meses = sum(1 for h in historico if h["valor"] is not None)
    if n_meses == 12:
        modo = "automatico"
        rbt12, rbt12_ext = round(sum(tot_i.values()), 2), round(sum(tot_x.values()), 2)
    elif t["rbt12_informado"] is not None or (emp["exportacao"] and t["rbt12_ext_informado"] is not None):
        modo = "informado"
        rbt12 = t["rbt12_informado"] if t["rbt12_informado"] is not None else round(
            simples.rbt12_proporcional([h["interno"] for h in historico if h["valor"] is not None], receita_int_mes), 2)
        rbt12_ext = (t["rbt12_ext_informado"] if t["rbt12_ext_informado"] is not None else round(
            simples.rbt12_proporcional([h["externo"] for h in historico if h["valor"] is not None],
                                       receita_ext_mes), 2)) if emp["exportacao"] else 0
    else:
        modo = "proporcional"
        rbt12 = round(simples.rbt12_proporcional([h["interno"] for h in historico if h["valor"] is not None],
                                                 receita_int_mes), 2)
        rbt12_ext = round(simples.rbt12_proporcional([h["externo"] for h in historico if h["valor"] is not None],
                                                     receita_ext_mes), 2) if emp["exportacao"] else 0
    calc = []
    for a in anexos_calc:
        r = fat.get(a)
        si, sx = soma_fil.get(a, (0, 0))
        interna = ((r["receita_interna"] if r else 0) or 0) + si
        exp = ((r["receita_exportacao"] if r else 0) or 0) + sx
        c = simples.calcular(a, rbt12, interna, exp if emp["exportacao"] else 0, rbt12_ext)
        c.update(nome=simples.ANEXOS[a], interna=r["receita_interna"] if r else None,
                 exportacao_valor=r["receita_exportacao"] if r else None, proprio=a in anexos,
                 interna_grupo=round(interna, 2), exportacao_grupo=round(exp, 2))
        calc.append(c)
    if emp["exportacao"]:
        av = simples.avisos(rbt12, "mercado interno") + simples.avisos(rbt12_ext, "exportação")
    else:
        av = simples.avisos(rbt12)
    return {"anexos": anexos, "calc": calc, "rbt12": rbt12, "rbt12_ext": rbt12_ext,
            "rbt12_total": round(rbt12 + rbt12_ext, 2), "modo": modo, "n_meses": n_meses,
            "historico": historico, "receita_mes": receita_mes, "receita_int_mes": receita_int_mes,
            "receita_ext_mes": receita_ext_mes, "total": round(sum(c["total"] for c in calc), 2),
            "receita_propria": round(own_int + own_ext, 2), "receita_int_propria": round(own_int, 2),
            "receita_ext_propria": round(own_ext, 2), "filiais": fil_info,
            "matriz": {"id": matriz["id"], "nome": matriz["nome"], "codigo": matriz["codigo"]} if matriz else None,
            "avisos": av, "rbt12_informado": t["rbt12_informado"], "rbt12_ext_informado": t["rbt12_ext_informado"],
            "exportacao": bool(emp["exportacao"]), "notas": conferencia_notas(emp, comp, own_int, own_ext) if com_notas else None}


def conferencia_notas(emp, comp, informado_int=None, informado_ext=None):
    """v1.17: faturamento lido dos relatórios da pasta de notas da empresa, comparado com o informado."""
    pasta = caminho_pasta_notas(emp, comp)
    if not pasta:
        return None
    try:
        r = relatorios_mod.conferir_pasta(pasta, emp["cnpj"], comp, pasta_confirmada=pasta_notas_confirmada(emp))
    except Exception as e:  # pasta de rede fora do ar etc.
        return {"pasta": pasta, "existe": False, "erro": str(e)}
    if informado_int is not None:
        exp = bool(emp["exportacao"])
        r["dif_int"] = round((informado_int or 0) - (r["total_interno"] if exp else r["total"]), 2)
        r["dif_ext"] = round((informado_ext or 0) - r["exterior"], 2) if exp else 0
        r["confere"] = r["tem_algum"] and abs(r["dif_int"]) < 0.01 and abs(r["dif_ext"]) < 0.01
    return r


def pasta_notas_confirmada(emp):
    """v1.18: o usuário disse "Sim, está correta" para este caminho de pasta de notas (vale até o caminho mudar)."""
    ok = emp["pasta_notas_ok"] if "pasta_notas_ok" in emp.keys() else None
    return bool(ok) and ok == (emp["pasta_notas"] or "")


@app.route("/empresa/<int:empresa_id>/pasta_notas_ok", methods=["POST"])
@login_required
def confirmar_pasta_notas(empresa_id):
    """v1.18: botão "Sim, está correta" do aviso de pasta de notas com muitas subpastas."""
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if emp is None:
        abort(404)
    if not pode_acessar(empresa_id):
        abort(403)
    db().execute("UPDATE empresas SET pasta_notas_ok=? WHERE id=?", (emp["pasta_notas"] or "", empresa_id))
    log("Confirmou pasta de notas", empresa_id, detalhe=f"{emp['nome']}; {emp['pasta_notas'] or ''}")
    db().commit()
    flash("Pasta de notas confirmada. A conferência pelos relatórios foi feita.", "ok")
    return redirect(url_for("tarefa", empresa_id=empresa_id))


@app.route("/empresa/<int:empresa_id>/anexos", methods=["POST"])
@login_required
def definir_anexos(empresa_id):
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if emp is None:
        abort(404)
    if not pode_editar_empresa(empresa_id):
        abort(403)
    anexos = anexos_do_form()
    exp = 1 if request.form.get("exportacao") else 0
    db().execute("UPDATE empresas SET anexos=?, exportacao=? WHERE id=?", (anexos, exp, empresa_id))
    log("Alterou empresa", empresa_id, detalhe=f"{emp['nome']}; anexos: {anexos.replace(',', ', ') or 'nenhum'}; "
        f"exportação: {'sim' if exp else 'não'}")
    db().commit()
    flash("Anexos do Simples salvos." if anexos else "Marque pelo menos um anexo.", "ok" if anexos else "erro")
    return redirect(url_for("tarefa", empresa_id=empresa_id))


@app.route("/empresa/<int:empresa_id>/faturamento", methods=["POST"])
@login_required
def faturamento(empresa_id):
    """Salvamento automático do faturamento/RBT12 (balão do Simples Nacional)."""
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if emp is None:
        abort(404)
    if not pode_acessar(empresa_id):
        abort(403)
    comp = comp_atual()
    t = get_tarefa(empresa_id, comp)
    if t["status"] == "concluida":
        return {"ok": False, "erro": "Empresa já concluída nesta competência. Reabra para alterar."}, 409
    campo = request.form.get("campo", "")
    try:
        valor = num_br(request.form.get("valor", ""))
    except ValueError:
        return {"ok": False, "erro": "Valor inválido. Use por exemplo 12.345,67"}, 400
    if campo == "rbt12":
        if t["rbt12_informado"] != valor:
            db().execute("UPDATE tarefas SET rbt12_informado=? WHERE id=?", (valor, t["id"]))
            log("Informou RBT12" + (" mercado interno" if emp["exportacao"] else ""), empresa_id, comp,
                "removido" if valor is None else f"R$ {f_brl(valor)}")
    elif campo == "rbt12_ext":
        if t["rbt12_ext_informado"] != valor:
            db().execute("UPDATE tarefas SET rbt12_ext_informado=? WHERE id=?", (valor, t["id"]))
            log("Informou RBT12 exportação", empresa_id, comp, "removido" if valor is None else f"R$ {f_brl(valor)}")
    else:
        tipo, _, anexo = campo.partition("_")
        if tipo not in ("interna", "exportacao") or anexo not in anexos_de(emp):
            return {"ok": False, "erro": "Campo inválido. Recarregue a página."}, 400
        col = "receita_interna" if tipo == "interna" else "receita_exportacao"
        atual = db().execute(f"SELECT {col} FROM faturamento WHERE tarefa_id=? AND anexo=?",
                             (t["id"], anexo)).fetchone()
        if atual is None or atual[0] != valor:
            db().execute(
                f"INSERT INTO faturamento(tarefa_id, anexo, {col}, usuario_id, atualizado_em) VALUES(?,?,?,?,?) "
                f"ON CONFLICT(tarefa_id, anexo) DO UPDATE SET {col}=excluded.{col}, "
                "usuario_id=excluded.usuario_id, atualizado_em=excluded.atualizado_em",
                (t["id"], anexo, valor or 0, g.user["id"], agora()))
            log("Informou faturamento", empresa_id, comp,
                f"Anexo {anexo} {'exportação' if tipo == 'exportacao' else 'mercado interno'}: R$ {f_brl(valor or 0)}")
            iniciar(t)
    db().commit()
    t = db().execute("SELECT * FROM tarefas WHERE id=?", (t["id"],)).fetchone()
    p = painel_simples(emp, t)
    return {"ok": True, "html": render_template("_simples_resultado.html", s=p, emp=emp, t=t)}


@app.route("/empresa/<int:empresa_id>/itens", methods=["POST"])
@perm_required("checklist_empresa")
def editar_itens(empresa_id):
    """Adiciona, edita, remove ou restaura itens do checklist desta empresa.
    Vale da competência selecionada em diante; competências anteriores não mudam."""
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if emp is None:
        abort(404)
    if not pode_acessar(empresa_id):
        abort(403)
    comp = comp_atual()
    t = get_tarefa(empresa_id, comp)
    if t["status"] == "concluida":
        flash("Empresa concluída nesta competência: reabra para alterar o checklist.", "erro")
        return redirect(url_for("tarefa", empresa_id=empresa_id))
    acao = request.values.get("acao")
    iid = request.values.get("item_id", "")
    iid = int(iid) if iid.isdigit() else 0
    a_partir = f" (a partir de {fmt_comp(comp)})"
    it = None
    if acao in ("editar", "remover"):
        it = db().execute(f"SELECT ci.* FROM checklist_itens ci WHERE ci.id=:i AND {aplica(':e', ':c')}",
                          {"i": iid, "e": empresa_id, "c": comp}).fetchone()
        if it is None:
            abort(404)
    if acao == "adicionar":
        desc = request.form.get("descricao", "").strip()
        grupo = request.form.get("grupo", "").strip() or "Outros"
        if not desc:
            flash("Escreva a descrição do item.", "erro")
        else:
            ordem = db().execute("SELECT COALESCE(MAX(ordem),0) FROM checklist_itens WHERE grupo=? AND ativo=1 "
                                 "AND (empresa_id IS NULL OR empresa_id=?)", (grupo, empresa_id)).fetchone()[0]
            if not ordem:
                ordem = db().execute("SELECT COALESCE(MAX(ordem),0) FROM checklist_itens").fetchone()[0] + 10
            db().execute("INSERT INTO checklist_itens(ordem, grupo, descricao, empresa_id, desde, link, link_texto) "
                         "VALUES(?,?,?,?,?,?,?)", (ordem + 1, grupo, desc, empresa_id, comp,
                                                  request.form.get("link", "").strip(),
                                                  request.form.get("link_texto", "").strip()))
            log("Adicionou item ao checklist da empresa", empresa_id, comp, f"{grupo}: {desc}{a_partir}")
            flash(f"Item adicionado ao checklist desta empresa{a_partir}.", "ok")
    elif acao == "editar":
        desc = request.form.get("descricao", "").strip() or it["descricao"]
        link = request.form.get("link", it["link"] or "").strip()
        link_texto = request.form.get("link_texto", it["link_texto"] or "").strip()
        mudou_link = (link, link_texto) != ((it["link"] or ""), (it["link_texto"] or ""))
        if desc == it["descricao"] and not mudou_link:
            return redirect(url_for("tarefa", empresa_id=empresa_id))
        if it["empresa_id"]:
            iid_novo = nova_versao_item(it, comp, desc, it["grupo"]) if desc != it["descricao"] else it["id"]
            db().execute("UPDATE checklist_itens SET link=?, link_texto=? WHERE id=?", (link, link_texto, iid_novo))
        else:  # item do modelo geral: a empresa passa a ter uma cópia própria com o novo texto/link
            ocultar_item(empresa_id, it["id"], comp, "editado")
            novo = db().execute(
                "INSERT INTO checklist_itens(ordem, grupo, descricao, empresa_id, desde, origem_id, obrigacao, link, "
                "link_texto) VALUES(?,?,?,?,?,?,?,?,?)", (it["ordem"], it["grupo"], desc, empresa_id, comp, it["id"],
                                                         it["obrigacao"], link, link_texto)).lastrowid
            mover_marcacoes(it["id"], novo, comp, empresa_id)
        det = f"{it['descricao']} → {desc}" if desc != it["descricao"] else desc
        if mudou_link:
            det += f"; link: {link_texto + ' = ' if link_texto else ''}{link or 'nenhum'}"
        log("Editou item do checklist da empresa", empresa_id, comp, det + a_partir)
        flash(f"Item alterado{a_partir}. Competências anteriores não mudam.", "ok")
    elif acao == "remover":
        if it["empresa_id"]:
            encerrar_item(it, comp)
        else:
            ocultar_item(empresa_id, it["id"], comp)
        log("Removeu item do checklist da empresa", empresa_id, comp, it["descricao"] + a_partir)
        flash(f"Item removido do checklist desta empresa{a_partir}: {it['descricao']}", "ok")
    elif acao == "restaurar":
        ocultos = db().execute(f"SELECT * FROM empresa_item_oculto o WHERE empresa_id=:e AND item_id=:i "
                               f"AND tipo='removido' AND {vigente('o', ':c')}",
                               {"e": empresa_id, "i": iid, "c": comp}).fetchall()
        for o in ocultos:
            if o["desde"] and o["desde"] >= comp:
                db().execute("DELETE FROM empresa_item_oculto WHERE id=?", (o["id"],))
            else:
                db().execute("UPDATE empresa_item_oculto SET ate=? WHERE id=?", (comp, o["id"]))
        it = db().execute("SELECT * FROM checklist_itens WHERE id=?", (iid,)).fetchone()
        if ocultos and it:
            log("Restaurou item do checklist da empresa", empresa_id, comp, it["descricao"] + a_partir)
            flash(f"Item restaurado{a_partir}: {it['descricao']}", "ok")
    db().commit()
    return redirect(url_for("tarefa", empresa_id=empresa_id))


# --------------------------------------------------------------------------
# Pedidos de reabertura
# --------------------------------------------------------------------------
def pedidos_para_mim():
    return db().execute(
        "SELECT p.*, us.nome AS solicitante, e.nome AS empresa, e.codigo FROM pedidos_reabertura p "
        "LEFT JOIN usuarios us ON us.id=p.solicitante_id LEFT JOIN empresas e ON e.id=p.empresa_id "
        "WHERE p.status='pendente' AND p.destinatario_id=? ORDER BY p.id", (g.user["id"],)).fetchall()


def resolver_pedidos_da_tarefa(t, status, resposta):
    db().execute("UPDATE pedidos_reabertura SET status=?, resposta=?, resolvido_em=?, resolvido_por=? "
                 "WHERE tarefa_id=? AND status='pendente'", (status, resposta, agora(), g.user["id"], t["id"]))


@app.route("/empresa/<int:empresa_id>/pedir-reabertura", methods=["POST"])
@login_required
def pedir_reabertura(empresa_id):
    if not pode_acessar(empresa_id):
        abort(403)
    comp = comp_atual()
    t = get_tarefa(empresa_id, comp)
    dest = request.form.get("destinatario_id", "")
    motivo = request.form.get("motivo", "").strip()
    validos = {u["id"]: u for u in usuarios_com_permissao("reabrir", exceto=g.user["id"])}
    d = validos.get(int(dest)) if dest.isdigit() else None
    if t["status"] != "concluida":
        flash("Esta empresa não está finalizada.", "erro")
    elif d is None:
        flash("Escolha para quem enviar o pedido.", "erro")
    elif not motivo:
        flash("Explique o motivo da reabertura.", "erro")
    elif db().execute("SELECT 1 FROM pedidos_reabertura WHERE tarefa_id=? AND status='pendente'",
                      (t["id"],)).fetchone():
        flash("Já existe um pedido de reabertura aguardando resposta para esta empresa.", "erro")
    else:
        db().execute("INSERT INTO pedidos_reabertura(tarefa_id, empresa_id, competencia, solicitante_id, "
                     "destinatario_id, motivo, criado_em) VALUES(?,?,?,?,?,?,?)",
                     (t["id"], empresa_id, comp, g.user["id"], d["id"], motivo, agora()))
        log("Pediu reabertura", empresa_id, comp, f"Para {d['nome']}: {motivo}")
        db().commit()
        flash(f"Pedido de reabertura enviado para {d['nome']}.", "ok")
    return redirect(url_for("tarefa", empresa_id=empresa_id))


CAMPOS_CADASTRO = [("nome", "Nome"), ("cnpj", "CNPJ"), ("regime", "Regime"), ("anexos", "Anexos do Simples"),
                   ("exportacao", "Exportação"), ("email", "E-mail"), ("pasta", "Pasta da empresa"),
                   ("cidade", "Cidade"), ("uf", "UF"), ("modelo_id", "Modelo de checklist"), ("obrigacoes", "Obrigações")]
COLUNAS_EMPRESA = {"nome", "cnpj", "regime", "anexos", "exportacao", "email", "pasta", "cidade", "uf"}


def valor_campo(campo, v):
    if campo == "exportacao":
        return "sim" if str(v) in ("1", "True") else "não"
    if campo == "anexos":
        return (v or "").replace(",", ", ") or "nenhum"
    if campo == "modelo_id":
        return nome_modelo(int(v)) if str(v).isdigit() else "—"
    if campo == "obrigacoes":
        return ", ".join(v or []) or "nenhuma"
    return v or "—"


@app.route("/empresa/<int:empresa_id>/pedir-cadastro", methods=["GET", "POST"])
@login_required
def pedir_cadastro(empresa_id):
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if emp is None:
        abort(404)
    if not pode_acessar(empresa_id):
        abort(403)
    aprovadores = usuarios_com_permissao("empresas", exceto=g.user["id"])
    if request.method == "POST":
        novo = {"nome": request.form.get("nome", "").strip() or emp["nome"],
                "cnpj": request.form.get("cnpj", "").strip(), "regime": request.form.get("regime", "").strip(),
                "anexos": anexos_do_form(), "exportacao": 1 if request.form.get("exportacao") else 0,
                "email": request.form.get("email", "").strip(), "pasta": request.form.get("pasta", "").strip(),
                "cidade": request.form.get("cidade", "").strip(), "uf": request.form.get("uf", "").strip().upper()[:2]}
        mudou = {k: v for k, v in novo.items() if str(v or "") != str(emp[k] or "")}
        mod = request.form.get("modelo_id", "")
        if mod.isdigit() and int(mod) != modelo_da_empresa(empresa_id, comp_atual()):
            mudou["modelo_id"] = int(mod)
            mudou["_desde"] = comp_atual()
        nomes_obr = {o["id"]: o["nome"] for o in obrigacoes_lista()}
        obr = [nomes_obr[i] for i in sorted(ids_do_form("obrigacoes")) if i in nomes_obr]
        if sorted(obr) != sorted(obrigacoes_da_empresa(empresa_id)):
            mudou["obrigacoes"] = obr
        validos = {u["id"]: u for u in aprovadores}
        dest = request.form.get("destinatario_id", "")
        d = validos.get(int(dest)) if dest.isdigit() else None
        motivo = request.form.get("motivo", "").strip()
        if not mudou:
            flash("Nenhuma alteração em relação ao cadastro atual.", "erro")
        elif d is None:
            flash("Escolha para quem enviar o pedido.", "erro")
        else:
            db().execute("INSERT INTO pedidos_cadastro(empresa_id, solicitante_id, destinatario_id, dados, motivo, "
                         "criado_em) VALUES(?,?,?,?,?,?)", (empresa_id, g.user["id"], d["id"],
                                                             json.dumps(mudou, ensure_ascii=False), motivo, agora()))
            log("Pediu alteração de cadastro", empresa_id, detalhe=f"Para {d['nome']}: " + "; ".join(
                f"{dict(CAMPOS_CADASTRO)[k]}: {valor_campo(k, v)}" for k, v in mudou.items() if k in dict(CAMPOS_CADASTRO)))
            db().commit()
            flash(f"Pedido enviado para {d['nome']}. A alteração vale quando ele aprovar.", "ok")
            return redirect(url_for("tarefa", empresa_id=empresa_id))
    meus = db().execute("SELECT p.*, ud.nome AS destinatario FROM pedidos_cadastro p LEFT JOIN usuarios ud "
                        "ON ud.id=p.destinatario_id WHERE p.empresa_id=? ORDER BY p.id DESC LIMIT 20",
                        (empresa_id,)).fetchall()
    return render_template("pedir_cadastro.html", e=emp, anexos_e=anexos_de(emp), aprovadores=aprovadores,
                           obrigacoes=obrigacoes_lista(), obr_e=obrigacoes_da_empresa(empresa_id),
                           modelos=modelos_para_empresa(modelo_da_empresa(empresa_id, comp_atual())),
                           modelo_e=modelo_da_empresa(empresa_id, comp_atual()),
                           meus=meus, CAMPOS=dict(CAMPOS_CADASTRO), valor_campo=valor_campo,
                           STATUS_PEDIDO=STATUS_PEDIDO)


def n_pedidos_para(uid):
    n = 0
    if pode("reabrir"):
        n += db().execute("SELECT COUNT(*) FROM pedidos_reabertura WHERE status='pendente' AND destinatario_id=?",
                          (uid,)).fetchone()[0]
    if pode("empresas"):
        n += db().execute("SELECT COUNT(*) FROM pedidos_cadastro WHERE status='pendente' AND destinatario_id=?",
                          (uid,)).fetchone()[0]
    return n


@app.route("/pedidos", methods=["GET", "POST"])
@login_required
def pedidos():
    if not (pode("reabrir") or pode("empresas")):
        abort(403)
    if request.method == "POST" and request.form.get("tipo") == "cadastro":
        if not pode("empresas"):
            abort(403)
        pid = request.form.get("pedido_id", "")
        p = db().execute("SELECT * FROM pedidos_cadastro WHERE id=? AND status='pendente'",
                         (pid if pid.isdigit() else 0,)).fetchone()
        resposta = request.form.get("resposta", "").strip()
        if p is None:
            flash("Pedido não encontrado ou já respondido.", "erro")
        else:
            dados = json.loads(p["dados"] or "{}")
            aprovar = request.form.get("acao") == "aprovar"
            if aprovar:
                if "modelo_id" in dados:
                    definir_modelo(p["empresa_id"], int(dados["modelo_id"]), dados.get("_desde") or comp_atual())
                if "obrigacoes" in dados:
                    por_nome = {o["nome"]: o["id"] for o in obrigacoes_lista()}
                    salvar_obrigacoes(p["empresa_id"], [por_nome[n] for n in dados["obrigacoes"] if n in por_nome])
                campos = [k for k in dados if k in COLUNAS_EMPRESA]
                if campos:
                    db().execute(f"UPDATE empresas SET {', '.join(k + '=?' for k in campos)} WHERE id=?",
                                 [dados[k] for k in campos] + [p["empresa_id"]])
            db().execute("UPDATE pedidos_cadastro SET status=?, resposta=?, resolvido_em=?, resolvido_por=? "
                         "WHERE id=?", ("aprovado" if aprovar else "recusado", resposta, agora(), g.user["id"],
                                        p["id"]))
            log("Aprovou alteração de cadastro" if aprovar else "Recusou alteração de cadastro", p["empresa_id"],
                detalhe="; ".join(f"{dict(CAMPOS_CADASTRO).get(k, k)}: {valor_campo(k, v)}" for k, v in dados.items()
                                  if not k.startswith("_"))
                + (f" | Resposta: {resposta}" if resposta else ""))
            db().commit()
            flash("Alteração aprovada e aplicada ao cadastro." if aprovar else "Pedido recusado.", "ok")
        return redirect(url_for("pedidos"))
    if request.method == "POST" and not pode("reabrir"):
        abort(403)
    if request.method == "POST":
        pid = request.form.get("pedido_id", "")
        p = db().execute("SELECT * FROM pedidos_reabertura WHERE id=? AND status='pendente'",
                         (pid if pid.isdigit() else 0,)).fetchone()
        acao = request.form.get("acao")
        resposta = request.form.get("resposta", "").strip()
        if p is None:
            flash("Pedido não encontrado ou já respondido.", "erro")
        elif acao == "aprovar" and comp_fechada(p["competencia"]):
            flash(f"A competência {fmt_comp(p['competencia'])} está fechada: reabra a competência antes.", "erro")
        elif acao in ("aprovar", "recusar"):
            t = db().execute("SELECT * FROM tarefas WHERE id=?", (p["tarefa_id"],)).fetchone()
            sol = db().execute("SELECT nome FROM usuarios WHERE id=?", (p["solicitante_id"],)).fetchone()
            nome_sol = sol["nome"] if sol else "?"
            if acao == "aprovar":
                reabrir(t, f"Pedido de {nome_sol}: {p['motivo']}" + (f" | Resposta: {resposta}" if resposta else ""))
                resolver_pedidos_da_tarefa(t, "aprovado", resposta)
                flash("Pedido aprovado e empresa reaberta.", "ok")
            else:
                db().execute("UPDATE pedidos_reabertura SET status='recusado', resposta=?, resolvido_em=?, "
                             "resolvido_por=? WHERE id=?", (resposta, agora(), g.user["id"], p["id"]))
                log("Recusou reabertura", p["empresa_id"], p["competencia"],
                    f"Pedido de {nome_sol}" + (f": {resposta}" if resposta else ""))
                flash("Pedido recusado.", "ok")
            db().commit()
        return redirect(url_for("pedidos"))
    base = ("SELECT p.*, us.nome AS solicitante, ud.nome AS destinatario, ur.nome AS resolvido_por_nome, "
            "e.nome AS empresa, e.codigo FROM pedidos_reabertura p "
            "LEFT JOIN usuarios us ON us.id=p.solicitante_id LEFT JOIN usuarios ud ON ud.id=p.destinatario_id "
            "LEFT JOIN usuarios ur ON ur.id=p.resolvido_por LEFT JOIN empresas e ON e.id=p.empresa_id ")
    pendentes = db().execute(base + "WHERE p.status='pendente' ORDER BY (p.destinatario_id=?) DESC, p.id",
                             (g.user["id"],)).fetchall()
    resolvidos = db().execute(base + "WHERE p.status<>'pendente' ORDER BY p.id DESC LIMIT 100").fetchall()
    if not pode("reabrir"):
        pendentes, resolvidos = [], []
    cad = []
    if pode("empresas"):
        for r in db().execute(
                "SELECT p.*, us.nome AS solicitante, ud.nome AS destinatario, ur.nome AS resolvido_por_nome, "
                "e.nome AS empresa, e.codigo FROM pedidos_cadastro p LEFT JOIN usuarios us ON us.id=p.solicitante_id "
                "LEFT JOIN usuarios ud ON ud.id=p.destinatario_id LEFT JOIN usuarios ur ON ur.id=p.resolvido_por "
                "LEFT JOIN empresas e ON e.id=p.empresa_id ORDER BY p.status<>'pendente', "
                "(p.destinatario_id=?) DESC, p.id DESC LIMIT 100", (g.user["id"],)).fetchall():
            atual = db().execute("SELECT * FROM empresas WHERE id=?", (r["empresa_id"],)).fetchone()
            dados = json.loads(r["dados"] or "{}")
            difs = []
            for k, v in dados.items():
                if k.startswith("_"):
                    continue
                if k == "modelo_id":
                    antes = modelo_da_empresa(r["empresa_id"], dados.get("_desde") or comp_atual())
                elif k == "obrigacoes":
                    antes = obrigacoes_da_empresa(r["empresa_id"])
                else:
                    antes = atual[k] if atual else None
                difs.append((dict(CAMPOS_CADASTRO).get(k, k), valor_campo(k, antes), valor_campo(k, v)))
            cad.append((r, difs))
    return render_template("pedidos.html", pendentes=pendentes, resolvidos=resolvidos, STATUS_PEDIDO=STATUS_PEDIDO,
                           cad=cad)


@app.route("/lote", methods=["POST"])
@perm_required("lote")
def lote():
    comp = comp_atual()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    acao = request.form.get("acao_lote", "")
    voltar = interno(request.form.get("voltar"), url_for("empresas"))
    if not ids:
        flash("Selecione ao menos uma empresa.", "erro")
        return redirect(voltar)
    ids = [i for i in ids if pode_acessar(i)]
    feitos, ignorados, sem_mov = 0, 0, 0
    if acao == "emprestar":
        para = request.form.get("para_id", "")
        ini, fim = le_comp(request.form.get("emp_de", "")), le_comp(request.form.get("emp_ate", ""))
        if not para.isdigit() or not ini or not fim or ini > fim:
            flash("Para emprestar, escolha o usuário e o período (MM/AAAA até MM/AAAA).", "erro")
            return redirect(voltar)
        avisos = []
        for i in ids:
            if responsavel_de(i):
                dono = g.user["id"]
            elif pode_atribuir():
                donos = [r[0] for r in db().execute("SELECT usuario_id FROM usuario_empresa WHERE empresa_id=?", (i,))]
                dono = donos[0] if len(donos) == 1 else None
            else:
                dono = None
            if dono is None:
                ignorados += 1
                continue
            ok, motivo = emprestar(i, dono, int(para), ini, fim)
            if ok:
                feitos += 1
            else:
                ignorados += 1
                avisos.append(motivo)
        db().commit()
        flash(f"{feitos} empresa(s) emprestada(s) de {fmt_comp(ini)} até {fmt_comp(fim)}."
              + (f" {ignorados} não emprestada(s) ({'; '.join(sorted(set(avisos))) or 'você não é o responsável'})."
                 if ignorados else ""), "ok" if feitos else "erro")
        return redirect(voltar)
    if acao not in ("atribuir", "desatribuir"):
        travadas = [i for i in ids if trava_emprestimo(i, comp)]
        if travadas:
            ignorados += len(travadas)
            ids = [i for i in ids if i not in travadas]
    tarefas = [get_tarefa(i, comp) for i in ids]

    if acao == "iniciar":
        for t in tarefas:
            feitos += iniciar(t)
    elif acao == "marcar":
        item_id = request.form.get("item_id", "")
        st = request.form.get("item_status", "ok")
        if st not in STATUS_ITEM:
            st = "ok"
        if item_id != "todos" and not db().execute("SELECT 1 FROM checklist_itens WHERE id=? AND ativo=1",
                                                   (item_id if item_id.isdigit() else 0,)).fetchone():
            flash("Escolha o item do checklist.", "erro")
            return redirect(voltar)
        for t in tarefas:
            if t["status"] == "concluida":
                ignorados += 1
                continue
            itens = [it for it in itens_empresa(t["empresa_id"], comp)
                     if item_id == "todos" or str(it["id"]) == item_id]
            if not itens:  # item removido/alterado no checklist desta empresa
                ignorados += 1
                continue
            mud = [it for it in itens if marcar_item(t, it, st)]
            if mud:
                iniciar(t)
                desc = "todos os itens" if item_id == "todos" else itens[0]["descricao"]
                log("Atualizou checklist (lote)", t["empresa_id"], comp, f"{desc}: {STATUS_ITEM[st]}")
                feitos += 1
    elif acao == "finalizar":
        for t in tarefas:
            t = db().execute("SELECT * FROM tarefas WHERE id=?", (t["id"],)).fetchone()
            res = finalizar(t)
            if res == "ok":
                if rascunho_ao_finalizar(db().execute("SELECT * FROM tarefas WHERE id=?", (t["id"],)).fetchone()) \
                        == "sem_movimento":
                    sem_mov += 1
                feitos += 1
            elif res == "pendente":
                ignorados += 1
    elif acao == "reabrir" and pode("reabrir"):
        for t in tarefas:
            if reabrir(t, "Reabertura em lote"):
                resolver_pedidos_da_tarefa(t, "aprovado", "Reaberta em lote")
                feitos += 1
    elif acao in ("atribuir", "desatribuir") and pode_atribuir():
        uid = request.form.get("usuario_id", "")
        u = db().execute("SELECT * FROM usuarios WHERE id=?", (uid if uid.isdigit() else 0,)).fetchone()
        if not u:
            flash("Escolha o usuário.", "erro")
            return redirect(voltar)
        for i in ids:
            if acao == "atribuir":
                cur = db().execute("INSERT OR IGNORE INTO usuario_empresa(usuario_id, empresa_id) VALUES(?,?)",
                                   (u["id"], i))
            else:
                cur = db().execute("DELETE FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?", (u["id"], i))
            if cur.rowcount:
                feitos += 1
                log("Atribuiu responsável" if acao == "atribuir" else "Removeu responsável", i, None, u["nome"])
    else:
        flash("Escolha a ação em lote (ou você não tem permissão para ela).", "erro")
        return redirect(voltar)
    db().commit()
    msg = f"Ação em lote aplicada em {feitos} empresa(s)."
    if ignorados:
        msg += f" {ignorados} não alterada(s) (já concluídas, com itens pendentes ou sem esse item no checklist)."
    if sem_mov:
        msg += f" {sem_mov} sem rascunho de e-mail (filial ou nenhum imposto a pagar)."
    flash(msg, "ok" if feitos else "erro")
    return redirect(voltar)


# --------------------------------------------------------------------------
# Fechamento de competência
# --------------------------------------------------------------------------
def comp_fechada(c):
    if "comp_fechadas" not in g:
        g.comp_fechadas = {r["competencia"]: r for r in db().execute(
            "SELECT f.*, u.nome AS por FROM competencias_fechadas f LEFT JOIN usuarios u ON u.id=f.fechado_por")}
    return g.comp_fechadas.get(c)


# telas que alteram dados da competência selecionada
BLOQUEADAS_SE_FECHADA = {"tarefa", "marcar", "faturamento", "editar_itens", "pedir_reabertura", "lote", "controle",
                         "gerar_email",
                         "admin_checklist"}


@app.before_request
def trava_competencia():
    if request.method != "POST" or g.get("user") is None or request.endpoint not in BLOQUEADAS_SE_FECHADA:
        return None
    c = comp_atual()
    if not comp_fechada(c):
        return None
    msg = f"A competência {fmt_comp(c)} está fechada. Peça ao Administrador para reabri-la."
    if request.endpoint in ("marcar", "faturamento"):
        return {"ok": False, "erro": msg}, 409
    flash(msg, "erro")
    return redirect(request.referrer or url_for("dashboard"))


TRAVADAS_EMPRESTIMO = {"tarefa", "marcar", "faturamento", "editar_itens", "controle", "gerar_email"}


@app.before_request
def trava_emprestada():
    """v1.17: empresa emprestada só é alterada por quem a recebeu, e só nas competências do período."""
    if request.method != "POST" or g.get("user") is None or request.endpoint not in TRAVADAS_EMPRESTIMO:
        return None
    eid = (request.view_args or {}).get("empresa_id")
    if not eid:
        return None
    msg = trava_emprestimo(eid, comp_atual())
    if not msg:
        return None
    if request.endpoint in ("marcar", "faturamento"):
        return {"ok": False, "erro": msg}, 409
    flash(msg, "erro")
    return redirect(request.referrer or url_for("dashboard"))


# --------------------------------------------------------------------------
# v1.17: empréstimo de empresas (férias etc.)
# --------------------------------------------------------------------------
def empresas_do_dono(dono_id):
    return db().execute("SELECT e.* FROM empresas e JOIN usuario_empresa ue ON ue.empresa_id=e.id "
                        "WHERE ue.usuario_id=? AND e.ativa=1 ORDER BY CAST(e.codigo AS INTEGER), e.codigo, e.nome",
                        (dono_id,)).fetchall()


def emprestar(empresa_id, dono_id, para_id, ini, fim):
    """Cria o empréstimo. Devolve (True, None) ou (False, motivo)."""
    if dono_id == para_id:
        return False, "não dá para emprestar para o próprio responsável"
    if not responsavel_de(empresa_id, dono_id):
        return False, "quem empresta precisa ser responsável pela empresa"
    if responsavel_de(empresa_id, para_id):
        return False, "quem recebe já é responsável por ela"
    choque = db().execute("SELECT 1 FROM emprestimos WHERE empresa_id=? AND dono_id=? AND status='ativo' "
                          "AND comp_ini<=? AND comp_fim>=?", (empresa_id, dono_id, fim, ini)).fetchone()
    if choque:
        return False, "já está emprestada em parte desse período"
    fechadas = [c["competencia"] for c in db().execute(
        "SELECT competencia FROM competencias_fechadas WHERE competencia BETWEEN ? AND ?", (ini, fim))]
    if fechadas:
        return False, f"a competência {fmt_comp(fechadas[0])} já está fechada"
    db().execute("INSERT INTO emprestimos(empresa_id, dono_id, para_id, comp_ini, comp_fim, criado_em, criado_por) "
                 "VALUES(?,?,?,?,?,?,?)", (empresa_id, dono_id, para_id, ini, fim, agora(), g.user["id"]))
    nomes = {r["id"]: r["nome"] for r in db().execute("SELECT id, nome FROM usuarios WHERE id IN (?,?)",
                                                         (dono_id, para_id))}
    log("Emprestou empresa", empresa_id, None,
        f"De {nomes.get(dono_id)} para {nomes.get(para_id)}, de {fmt_comp(ini)} até {fmt_comp(fim)}")
    return True, None


def comps_comecadas(em):
    """Competências do empréstimo em que quem recebeu já mexeu na empresa (iniciou, marcou item ou finalizou)."""
    return [r[0] for r in db().execute(
        "SELECT t.competencia FROM tarefas t WHERE t.empresa_id=? AND t.competencia BETWEEN ? AND ? "
        "AND t.status<>'pendente' AND (t.iniciado_por=? OR t.finalizado_por=? OR EXISTS (SELECT 1 FROM tarefa_itens ti "
        "WHERE ti.tarefa_id=t.id AND ti.usuario_id=?)) ORDER BY t.competencia",
        (em["empresa_id"], em["comp_ini"], em["comp_fim"], em["para_id"], em["para_id"], em["para_id"]))]


def cancelar_emprestimo(em):
    """O dono cancela: volta tudo, menos as competências que o outro já começou (ficam com ele até devolver)."""
    comecadas = comps_comecadas(em)
    if not comecadas:
        db().execute("UPDATE emprestimos SET status='cancelado', cancelado_em=?, cancelado_por=? WHERE id=?",
                     (agora(), g.user["id"], em["id"]))
        log("Cancelou empréstimo", em["empresa_id"], None,
            f"De {fmt_comp(em['comp_ini'])} até {fmt_comp(em['comp_fim'])}")
        return "cancelado"
    db().execute("UPDATE emprestimos SET comp_fim=?, fim_original=COALESCE(fim_original, comp_fim), cancelado_em=?, "
                 "cancelado_por=? WHERE id=?", (comecadas[-1], agora(), g.user["id"], em["id"]))
    log("Cancelou empréstimo (parcial)", em["empresa_id"], None,
        "Fica com quem recebeu até devolver: " + ", ".join(fmt_comp(c) for c in comecadas))
    return "mantido"


def emprestimos_lista(where, args):
    return db().execute(
        "SELECT em.*, e.nome AS empresa, e.codigo, ud.nome AS dono, up.nome AS para FROM emprestimos em "
        "JOIN empresas e ON e.id=em.empresa_id LEFT JOIN usuarios ud ON ud.id=em.dono_id "
        f"LEFT JOIN usuarios up ON up.id=em.para_id WHERE {where} "
        "ORDER BY em.status<>'ativo', em.comp_ini DESC, CAST(e.codigo AS INTEGER), e.nome LIMIT 1000", args).fetchall()


@app.route("/emprestimos", methods=["GET", "POST"])
@login_required
def emprestimos():
    uid = g.user["id"]
    if request.method == "POST":
        acao = request.form.get("acao", "")
        ids = [int(i) for i in request.form.getlist("emp_ids") if i.isdigit()]
        n, avisos = 0, []
        if acao == "emprestar":
            dono = request.form.get("dono_id", "")
            dono = int(dono) if dono.isdigit() and pode_atribuir() else uid
            para = request.form.get("para_id", "")
            ini, fim = le_comp(request.form.get("de", "")), le_comp(request.form.get("ate", ""))
            pu = db().execute("SELECT * FROM usuarios WHERE id=? AND ativo=1 AND apagado=0",
                              (int(para) if para.isdigit() else 0,)).fetchone()
            eids = [int(i) for i in request.form.getlist("empresas") if i.isdigit()]
            if not pu:
                flash("Escolha para quem emprestar.", "erro")
            elif not ini or not fim or ini > fim:
                flash("Informe o período: competência inicial e final (MM/AAAA), a final igual ou depois da inicial.", "erro")
            elif not eids:
                flash("Marque ao menos uma empresa.", "erro")
            else:
                for e in eids:
                    ok, motivo = emprestar(e, dono, pu["id"], ini, fim)
                    if ok:
                        n += 1
                    else:
                        nome = db().execute("SELECT nome FROM empresas WHERE id=?", (e,)).fetchone()
                        avisos.append(f"{nome[0] if nome else e}: {motivo}")
                if n:
                    flash(f"{n} empresa(s) emprestada(s) para {pu['nome']} de {fmt_comp(ini)} até {fmt_comp(fim)}. "
                          f"A partir de {fmt_comp(comp_mais(fim, 1))} elas voltam sozinhas.", "ok")
        elif acao in ("cancelar", "devolver"):
            for em in db().execute(f"SELECT * FROM emprestimos WHERE status='ativo' AND id IN "
                                   f"({','.join('?' * len(ids)) or 'NULL'})", ids).fetchall():
                if acao == "cancelar" and (em["dono_id"] == uid or pode_atribuir()):
                    if cancelar_emprestimo(em) == "mantido":
                        nome = db().execute("SELECT nome FROM empresas WHERE id=?", (em["empresa_id"],)).fetchone()[0]
                        avisos.append(f"{nome}: já começada por quem recebeu; só volta quando ele devolver "
                                      "(as competências não começadas voltaram)")
                    n += 1
                elif acao == "devolver" and (em["para_id"] == uid or pode_atribuir()):
                    db().execute("UPDATE emprestimos SET status='devolvido', devolvido_em=? WHERE id=?", (agora(), em["id"]))
                    log("Devolveu empresa emprestada", em["empresa_id"], None,
                        f"De {fmt_comp(em['comp_ini'])} até {fmt_comp(em['comp_fim'])}")
                    n += 1
            if n:
                flash(f"{n} empréstimo(s) {'cancelado(s)' if acao == 'cancelar' else 'devolvido(s)'}.", "ok")
            else:
                flash("Marque ao menos um empréstimo.", "erro")
        for a in avisos:
            flash(a, "erro")
        db().commit()
        return redirect(url_for("emprestimos", dono=request.form.get("dono_id", "")))
    dono = request.args.get("dono", "")
    dono = int(dono) if dono.isdigit() and pode_atribuir() else uid
    usuarios = db().execute("SELECT id, nome FROM usuarios WHERE ativo=1 AND apagado=0 ORDER BY nome").fetchall()
    meus = emprestimos_lista("em.dono_id=?", (uid,))
    recebidos = emprestimos_lista("em.para_id=?", (uid,))
    todos = emprestimos_lista("1=1", ()) if pode_atribuir() else []
    hoje = comp_padrao()
    return render_template("emprestimos.html", dono=dono, empresas=empresas_do_dono(dono), usuarios=usuarios,
                           meus=meus, recebidos=recebidos, todos=todos, hoje=hoje, comp_mais=comp_mais)


# --------------------------------------------------------------------------
# v1.17: NFS-e retroativas
# --------------------------------------------------------------------------
def num_nota(n):
    return (str(n or "").strip().lstrip("0")) or "0"


def empresa_por_cnpj(cnpj):
    """Empresa ativa (ou, se não houver, inativa) com o CNPJ (só dígitos)."""
    if not cnpj:
        return None
    if "mapa_cnpj" not in g:
        g.mapa_cnpj = {}
        for e in db().execute("SELECT id, cnpj, ativa FROM empresas ORDER BY ativa"):
            d = relatorios_mod.digitos(e["cnpj"])
            if d:
                g.mapa_cnpj[d.zfill(14)] = e["id"]  # ativa sobrescreve inativa
    return g.mapa_cnpj.get(cnpj.zfill(14))


def importar_retroativas(nome_arquivo, caminho):
    rels = relatorios_mod.ler_arquivo(caminho) or []
    rel = next((r for r in rels if r["tipo"] == "retroativas"), None)
    if rel is None:
        raise ValueError("A planilha não é um relatório de NFS-e retroativas (o título na A1 deve começar com "
                         "\"Relatório Retroativas\").")
    cur = db().execute("INSERT INTO nfse_retro_importacoes(arquivo, criado_em, usuario_id, n_notas, n_novas) "
                       "VALUES(?,?,?,?,0)", (nome_arquivo, agora(), g.user["id"], len(rel["notas"])))
    imp = cur.lastrowid
    novas = fechadas = sem_empresa = 0
    for n in rel["notas"]:
        eid = empresa_por_cnpj(n["cnpj_empresa"])
        chave = n["chave"] or f"{n['serie']}-{n['numero']}"
        fechada = 0
        if eid and n["competencia"]:
            t = db().execute("SELECT status FROM tarefas WHERE empresa_id=? AND competencia=?",
                             (eid, n["competencia"])).fetchone()
            fechada = 1 if t and t["status"] == "concluida" else 0
        existe = db().execute("SELECT id FROM nfse_retro WHERE cnpj_empresa=? AND tipo=? AND chave=?",
                              (n["cnpj_empresa"], n["tipo"], chave)).fetchone()
        if existe:  # já importada antes: só atualiza o cancelamento e a empresa
            db().execute("UPDATE nfse_retro SET cancelada=?, empresa_id=COALESCE(empresa_id, ?) WHERE id=?",
                         (int(n["cancelada"]), eid, existe[0]))
            continue
        db().execute(
            "INSERT INTO nfse_retro(importacao_id, empresa_id, cnpj_empresa, nome_empresa, tipo, numero, serie, chave, "
            "data, competencia, emissao, contraparte, valor, cancelada, exterior, criado_em, fechada_na_importacao) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (imp, eid, n["cnpj_empresa"], n["empresa"], n["tipo"], n["numero"], n["serie"], chave, n["data"],
             n["competencia"], n["emissao"], n["contraparte"], n["valor"], int(n["cancelada"]), int(n["exterior"]),
             agora(), fechada))
        novas += 1
        if eid is None:
            sem_empresa += 1
        elif fechada and not n["cancelada"]:
            fechadas += 1
            log("NFS-e retroativa em empresa já finalizada", eid, n["competencia"],
                f"Nota {n['numero']} ({n['tipo']}) R$ {f_brl(n['valor'])}, emitida em {n['emissao']}")
    db().execute("UPDATE nfse_retro_importacoes SET n_novas=? WHERE id=?", (novas, imp))
    log("Importou NFS-e retroativas", detalhe=f"{nome_arquivo}: {len(rel['notas'])} nota(s), {novas} nova(s), "
        f"{fechadas} em empresa já finalizada, {sem_empresa} sem empresa cadastrada")
    return len(rel["notas"]), novas, fechadas, sem_empresa


def retro_situacao(n, t_status, numeros_rel):
    """Texto e classe da situação de uma nota retroativa."""
    if n["cancelada"]:
        return "Cancelada", "neutro"
    if n["empresa_id"] is None:
        return "Empresa não cadastrada (CNPJ)", "neutro"
    if t_status == "concluida":
        if n["ciente_em"]:
            return "Empresa já estava finalizada · ciente", "ok"
        return "Empresa já finalizada: conferir", "erro"
    if n["tipo"] == "tomada":
        return "Tomada: conferir retenções", "info"
    if numeros_rel is None:
        return "Sem relatório de NFS-e na pasta de notas", "erro"
    if num_nota(n["numero"]) in numeros_rel:
        return "Está no relatório da pasta de notas", "ok"
    return "Não está no relatório da pasta de notas", "erro"


def numeros_nfse_da_pasta(emp, comp):
    """Números das NFS-e prestadas nos relatórios da pasta de notas (None se não houver relatório de NFS-e)."""
    r = conferencia_notas(emp, comp)
    if not r or not r.get("tem_nfse"):
        return None
    return {num_nota(x) for x in r["nfse_numeros"]}


def retroativas_da_tarefa(t, emp):
    """Notas retroativas da empresa na competência, com a situação calculada."""
    notas = db().execute("SELECT * FROM nfse_retro WHERE empresa_id=? AND competencia=? ORDER BY tipo, "
                         "CAST(numero AS INTEGER)", (t["empresa_id"], t["competencia"])).fetchall()
    if not notas:
        return []
    numeros = None
    if t["status"] != "concluida" and any(n["tipo"] == "prestada" and not n["cancelada"] for n in notas):
        numeros = numeros_nfse_da_pasta(emp, t["competencia"])
    out = []
    for n in notas:
        txt, cls = retro_situacao(n, t["status"], numeros)
        out.append(dict(n, situacao=txt, classe=cls))
    return out


def retroativas_para_mim():
    """Notas retroativas não canceladas, sem ciência, de empresas já finalizadas que são minhas ou que eu finalizei."""
    uid = g.user["id"]
    return db().execute(
        "SELECT r.*, e.nome AS empresa, e.codigo, t.finalizado_em, uf.nome AS finalizado_por_nome FROM nfse_retro r "
        "JOIN empresas e ON e.id=r.empresa_id JOIN tarefas t ON t.empresa_id=r.empresa_id AND "
        "t.competencia=r.competencia LEFT JOIN usuarios uf ON uf.id=t.finalizado_por "
        "WHERE r.cancelada=0 AND r.ciente_em IS NULL AND t.status='concluida' AND "
        f"(t.finalizado_por=? OR {sql_minhas('r.empresa_id', 'r.competencia', uid)}) "
        "ORDER BY r.competencia DESC, e.nome, CAST(r.numero AS INTEGER) LIMIT 300", (uid,)).fetchall()


@app.route("/retroativas", methods=["GET", "POST"])
@login_required
def retroativas():
    if request.method == "POST":
        acao = request.form.get("acao", "")
        if acao == "importar":
            f = request.files.get("arquivo")
            if not f or not f.filename.lower().endswith(".xlsx"):
                flash("Escolha a planilha .xlsx de NFS-e retroativas.", "erro")
                return redirect(url_for("retroativas"))
            pasta = os.path.join(DATA_DIR, "retroativas_importadas")
            os.makedirs(pasta, exist_ok=True)
            destino = os.path.join(pasta, datetime.now().strftime("%Y%m%d_%H%M%S_") +
                                   re.sub(r"[^\w.\- ]", "_", os.path.basename(f.filename)))
            f.save(destino)
            try:
                total, novas, fechadas, sem_emp = importar_retroativas(f.filename, destino)
            except Exception as e:
                db().rollback()
                flash(f"Não consegui importar: {e}", "erro")
                return redirect(url_for("retroativas"))
            db().commit()
            flash(f"{total} nota(s) lida(s), {novas} nova(s). {fechadas} em empresa já finalizada (quem finalizou e "
                  f"os responsáveis foram avisados no início). {sem_emp} de CNPJ sem empresa cadastrada."
                  + (" As demais já tinham sido importadas antes." if total > novas else ""), "ok")
            return redirect(url_for("retroativas"))
        if acao == "ciente":
            ids = [int(i) for i in request.form.getlist("retro_ids") if i.isdigit()]
            n = 0
            for r in db().execute(f"SELECT * FROM nfse_retro WHERE ciente_em IS NULL AND id IN "
                                  f"({','.join('?' * len(ids)) or 'NULL'})", ids).fetchall():
                if r["empresa_id"] and pode_acessar(r["empresa_id"], r["competencia"]) or pode("ver_todas"):
                    db().execute("UPDATE nfse_retro SET ciente_por=?, ciente_em=? WHERE id=?",
                                 (g.user["id"], agora(), r["id"]))
                    log("Ciente de NFS-e retroativa", r["empresa_id"], r["competencia"], f"Nota {r['numero']}")
                    n += 1
            db().commit()
            flash(f"{n} nota(s) marcada(s) como conferida(s)." if n else "Marque ao menos uma nota.", "ok" if n else "erro")
            return redirect(interno(request.form.get("voltar"), url_for("retroativas")))
        abort(400)
    filtro = request.args.get("f", "atencao")
    busca = request.args.get("q", "").strip()
    sql = ("SELECT r.*, e.nome AS empresa, e.codigo, t.status AS t_status, uc.nome AS ciente_nome FROM nfse_retro r "
           "LEFT JOIN empresas e ON e.id=r.empresa_id LEFT JOIN tarefas t ON t.empresa_id=r.empresa_id AND "
           "t.competencia=r.competencia LEFT JOIN usuarios uc ON uc.id=r.ciente_por WHERE 1=1")
    args = []
    if not pode("ver_todas"):
        sql += (f" AND (t.finalizado_por={int(g.user['id'])} OR "
                f"{sql_minhas('r.empresa_id', 'r.competencia', g.user['id'])})")
    if busca:
        sql += " AND (e.nome LIKE ? OR r.nome_empresa LIKE ? OR r.numero LIKE ? OR r.cnpj_empresa LIKE ?)"
        args += [f"%{busca}%"] * 4
    rows = db().execute(sql + " ORDER BY r.competencia DESC, COALESCE(e.nome, r.nome_empresa), r.tipo, "
                        "CAST(r.numero AS INTEGER) LIMIT 2000", args).fetchall()
    cache, lista = {}, []
    for n in rows:
        numeros = None
        if n["empresa_id"] and n["t_status"] != "concluida" and n["tipo"] == "prestada" and not n["cancelada"]:
            k = (n["empresa_id"], n["competencia"])
            if k not in cache:
                emp = db().execute("SELECT * FROM empresas WHERE id=?", (n["empresa_id"],)).fetchone()
                cache[k] = numeros_nfse_da_pasta(emp, n["competencia"])
            numeros = cache[k]
        txt, cls = retro_situacao(n, n["t_status"], numeros)
        if filtro == "atencao" and cls not in ("erro", "info"):
            continue
        lista.append(dict(n, situacao=txt, classe=cls))
    imps = db().execute("SELECT i.*, u.nome AS usuario FROM nfse_retro_importacoes i LEFT JOIN usuarios u "
                        "ON u.id=i.usuario_id ORDER BY i.id DESC LIMIT 10").fetchall()
    return render_template("retroativas.html", lista=lista, filtro=filtro, busca=busca, imps=imps)


@app.route("/competencia/fechar", methods=["POST"])
@perm_required("fechar_competencia")
def fechar_competencia():
    c = request.form.get("competencia", "")
    if not re.fullmatch(r"\d{4}-\d{2}", c):
        abort(400)
    acao = request.form.get("acao", "fechar")
    if acao == "reabrir":
        if not is_admin():
            abort(403)
        if db().execute("DELETE FROM competencias_fechadas WHERE competencia=?", (c,)).rowcount:
            log("Reabriu competência", competencia=c)
            flash(f"Competência {fmt_comp(c)} reaberta.", "ok")
    elif not comp_fechada(c):
        ensure_tarefas(c)
        abertas = db().execute("SELECT COUNT(*) FROM tarefas t JOIN empresas e ON e.id=t.empresa_id AND e.ativa=1 "
                               "WHERE t.competencia=? AND t.status<>'concluida'", (c,)).fetchone()[0]
        if abertas:
            flash(f"Ainda há {abertas} empresa(s) não finalizada(s) em {fmt_comp(c)}. "
                  "A competência só pode ser fechada com todas finalizadas.", "erro")
        else:
            db().execute("INSERT INTO competencias_fechadas(competencia, fechado_em, fechado_por) VALUES(?,?,?)",
                         (c, agora(), g.user["id"]))
            log("Fechou competência", competencia=c)
            flash(f"Competência {fmt_comp(c)} fechada. Nada mais pode ser alterado nela.", "ok")
    db().commit()
    return redirect(interno(request.form.get("voltar"), url_for("relatorio")))


# --------------------------------------------------------------------------
# Relatório mensal
# --------------------------------------------------------------------------
@app.route("/relatorio")
@perm_required("relatorios")
def relatorio():
    comp = comp_atual()
    ensure_tarefas(comp)
    tarefas = consulta_tarefas(comp)
    por_usuario = {}
    for t in tarefas:
        if t["status"] != "concluida" or not t["iniciado_em"]:
            continue
        seg = tempo_seg(t)
        u = por_usuario.setdefault(t["finalizado_por_nome"] or "—", [])
        u.append(seg)
    linhas_u = sorted(({"nome": n, "qtd": len(v), "total": fmt_dur(sum(v)), "medio": fmt_dur(sum(v) // len(v)),
                        "menor": fmt_dur(min(v)), "maior": fmt_dur(max(v))} for n, v in por_usuario.items()),
                      key=lambda x: -x["qtd"])
    if request.args.get("csv"):
        return csv_response(
            f"relatorio_{comp}.csv",
            ["Código", "Empresa", "Status", "Início", "Iniciado por", "Fim", "Finalizado por", "Tempo",
             "Tempo (minutos)"],
            [[t["codigo"], t["nome"], STATUS_TAREFA[t["status"]], f_dt(t["iniciado_em"]), t["iniciado_por_nome"],
              f_dt(t["finalizado_em"]), t["finalizado_por_nome"], f_dur(t),
              (tempo_seg(t) // 60) if t["iniciado_em"] and t["finalizado_em"] else ""] for t in tarefas])
    return render_template("relatorio.html", tarefas=tarefas, r=resumo(tarefas), por_usuario=linhas_u,
                           fechada=comp_fechada(comp))


# --------------------------------------------------------------------------
# E-mails: rascunho ao finalizar, editor, mensagens prontas e envio por SMTP
# --------------------------------------------------------------------------
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro"]
EMAIL_CFG = ["smtp_host", "smtp_porta", "smtp_seguranca", "smtp_usuario", "smtp_senha", "email_remetente",
             "email_nome", "email_assunto", "email_corpo", "email_assinatura", "email_anexos", "email_auto",
             "email_cc", "email_cco"]
EMAIL_PADRAO = {
    "smtp_porta": "587", "smtp_seguranca": "starttls", "email_auto": "1",
    "email_assunto": "{empresa} - Fechamento {competencia}",
    "email_corpo": "<div>{cumprimento},</div><div><br></div><div>Concluímos o fechamento fiscal da competência "
                   "<b>{competencia}</b> da empresa <b>{empresa}</b>.</div><div>Seguem em anexo as guias e "
                   "documentos do período.</div>{partes}",
    "email_anexos": "",
}


def cfg_email():
    return {k: get_config(k, EMAIL_PADRAO.get(k, "")) for k in EMAIL_CFG}


SMTP_USUARIO = ["smtp_host", "smtp_porta", "smtp_seguranca", "smtp_usuario", "smtp_senha", "email_remetente",
                "email_nome"]


def tem_conta_propria(u):
    return u is not None and bool((u["smtp_host"] or "").strip()) and bool((u["email_remetente"] or "").strip())


def cfg_envio(u=None):
    """Conta que envia (v1.14): a do usuário, se ele preencheu em Minhas mensagens; senão, a do escritório."""
    cfg = cfg_email()
    u = u if u is not None else g.get("user")
    if tem_conta_propria(u):
        for k in SMTP_USUARIO:
            cfg[k] = u[k] or ""
        cfg["smtp_porta"] = cfg["smtp_porta"] or ""
        cfg["smtp_seguranca"] = cfg["smtp_seguranca"] or "starttls"
        cfg["email_nome"] = cfg["email_nome"] or u["nome"]
    return cfg


TAGS_OK = {"p", "br", "b", "strong", "i", "em", "u", "s", "strike", "span", "div", "font", "a", "ul", "ol", "li",
           "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "table", "thead", "tbody", "tfoot", "tr", "td", "th",
           "hr", "img", "sub", "sup", "pre", "code", "small", "big", "center", "col", "colgroup", "caption"}
TAGS_SEM_FIM = {"br", "hr", "img", "col"}
ATTRS_OK = {"style", "class", "href", "target", "color", "face", "size", "align", "valign", "colspan", "rowspan",
            "width", "height", "src", "alt", "title", "border", "cellpadding", "cellspacing", "bgcolor", "rel",
            "contenteditable", "dir"}


class _Limpador(htmlparser.HTMLParser):
    """Sanitizador por lista do que é permitido: só tags/atributos de formatação de e-mail."""
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out, self.pula = [], 0

    def _url_ok(self, v, img=False):
        v = re.sub(r"[\s\x00-\x1f]", "", htmlmod.unescape(v or "")).lower()
        if img:
            return v.startswith(("http://", "https://", "cid:", "data:image/png", "data:image/jpeg", "data:image/gif"))
        return v.startswith(("http://", "https://", "mailto:", "#", "tel:")) or not re.match(r"^[a-z][a-z0-9+.-]*:", v)

    def _attrs(self, tag, attrs):
        out = []
        for k, v in attrs:
            k = (k or "").lower()
            v = v or ""
            if not (k in ATTRS_OK or re.fullmatch(r"data-[a-z0-9-]+", k)):
                continue
            if k == "href" and not self._url_ok(v):
                continue
            if k == "src" and not self._url_ok(v, img=True):
                continue
            if k == "style" and re.search(r"(?i)expression|javascript:|behavior|@import|url\s*\(", htmlmod.unescape(v)):
                continue
            if k == "contenteditable":
                continue
            out.append(f' {k}="{htmlmod.escape(htmlmod.unescape(v), quote=True)}"')
        if tag == "a" and any(k == "target" for k, _ in attrs):
            out.append(' rel="noopener noreferrer"')
        return "".join(out)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math"):
            self.pula += 1
            return
        if self.pula or tag not in TAGS_OK:
            return
        self.out.append(f"<{tag}{self._attrs(tag, attrs)}>")

    def handle_startendtag(self, tag, attrs):
        if not self.pula and tag in TAGS_OK:
            self.out.append(f"<{tag}{self._attrs(tag, attrs)}>")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math"):
            self.pula = max(0, self.pula - 1)
            return
        if not self.pula and tag in TAGS_OK and tag not in TAGS_SEM_FIM:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.pula:
            self.out.append(htmlmod.escape(data, quote=False))

    def handle_entityref(self, name):
        if not self.pula:
            self.out.append(f"&{name};")

    def handle_charref(self, name):
        if not self.pula:
            self.out.append(f"&#{name};")


def limpa_html(h):
    """Limpa o HTML vindo do editor: fica só a formatação (sem scripts, eventos, links javascript: etc.)."""
    p = _Limpador()
    p.feed(h or "")
    p.close()
    return "".join(p.out)


def cumprimento(quando=None):
    h = (quando or datetime.now()).hour
    # 00:00-11:59 Bom dia, 12:00-17:59 Boa tarde, 18:00-23:59 Boa noite
    return "Bom dia" if h < 12 else ("Boa tarde" if h < 18 else "Boa noite")


def vencimento_das(comp):
    """Dia 20 do mês seguinte à competência; sábado/domingo passam para segunda (feriados não são considerados)."""
    p = comp_mais(comp, 1)
    d = date(int(p[:4]), int(p[5:7]), 20)
    while d.weekday() >= 5:
        d = d.fromordinal(d.toordinal() + 1)
    return d.strftime("%d/%m/%Y")


# variáveis resolvidas só na hora do envio (dependem do horário)
VARS_NO_ENVIO = ("cumprimento", "data_envio", "hora_envio")

VARIAVEIS_AJUDA = [
    ("empresa", "nome da empresa"), ("codigo", "código"), ("cnpj", "CNPJ"), ("regime", "regime"),
    ("competencia", "competência (11/2026)"), ("competencia_anterior", "competência anterior"),
    ("competencia_seguinte", "competência seguinte"), ("mes", "mês por extenso"),
    ("mes_anterior", "mês anterior por extenso"), ("ano", "ano da competência"),
    ("cumprimento", "Bom dia / Boa tarde / Boa noite, pelo horário do envio"), ("data_envio", "data do envio"),
    ("hora_envio", "hora do envio"), ("hoje", "data de criação do rascunho"), ("usuario", "quem gerou"),
    ("responsaveis", "responsáveis pela empresa"), ("escritorio", "nome do remetente"),
    ("das", "DAS estimado (Simples)"), ("faturamento", "faturamento do mês (Simples)"),
    ("rbt12", "RBT12 do mercado interno (Simples)"), ("rbt12_externo", "RBT12 da exportação (Simples)"),
    ("aliquota", "alíquota efetiva (Simples)"),
    ("vencimento_das", "vencimento do DAS (dia 20 do mês seguinte)"), ("finalizado_em", "data em que finalizou"),
]


def nome_venc(imposto):
    """DAS -> venctoDAS; ICMS-ST -> venctoICMSST; 'CRF (PIS/COFINS)' -> venctoCRF."""
    s = unicodedata.normalize("NFKD", (imposto or "").split("(")[0]).encode("ascii", "ignore").decode()
    return "vencto" + re.sub(r"[^0-9A-Za-z]", "", s)


def variaveis_lista():
    """Todas as variáveis para o seletor "Inserir variável" (nome, descrição)."""
    lst = [(k, d) for k, d in VARIAVEIS_AJUDA]
    vistos = set()
    for o in ["DAS"] + [r[0] for r in db().execute("SELECT nome FROM obrigacoes ORDER BY ordem, nome")]:
        n = nome_venc(o)
        if n.lower() != "vencto" and n.lower() not in vistos:
            vistos.add(n.lower())
            lst.append((n, f"vencimento lido da guia (PDF) de {o}"))
    return lst


def chaves_venc():
    return {nome.lower() for nome, _ in variaveis_lista() if nome.lower().startswith("vencto")}


def imposto_do_anexo(a, tipo):
    """A qual imposto a guia pertence: pela origem (anexo do imposto ou da mensagem) ou, nos anexos gerais,
    pelo tipo lido (só o DAS é identificável com certeza)."""
    origem = a.get("origem") or ""
    for pref in ("imposto: ", "mensagem: "):
        if origem.startswith(pref):
            return origem[len(pref):]
    return "DAS" if tipo == "DAS" else None


def vencimentos_das_guias(anexos, comp):
    """Lê o vencimento de cada PDF anexado (guias.py). Devolve ({venctoX: data}, avisos).
    Nunca adivinha: guia não lida, ou guias do mesmo imposto com datas diferentes, deixam a variável vazia."""
    por_imp = {}
    for a in anexos:
        if not (a.get("caminho") or "").lower().endswith(".pdf"):
            continue
        r = guias_mod.ler_guia(a["caminho"])
        a["guia"] = r
        imp = imposto_do_anexo(a, r.get("tipo"))
        if imp:
            por_imp.setdefault(imp, []).append((a, r))
    vv, avisos = {}, []
    for imp, lst in por_imp.items():
        reconhecidas = [(a, r) for a, r in lst if r.get("tipo") != "DESCONHECIDO"]
        if not reconhecidas:
            avisos.append(f"{imp}: guia não reconhecida ({', '.join(a['nome'] for a, _ in lst)}). "
                          "Confira o vencimento à mão.")
            continue
        erros = [f"{a['nome']} ({r['erro']})" for a, r in reconhecidas if r.get("erro")]
        datas = sorted({r["vencimento"] for _, r in reconhecidas if r.get("vencimento")},
                       key=lambda d: (d[6:], d[3:5], d[:2]))
        if erros:
            avisos.append(f"{imp}: não deu para ler o vencimento com certeza: {'; '.join(erros)}. Confira à mão.")
        elif len(datas) > 1:
            avisos.append(f"{imp}: as guias têm vencimentos diferentes ({', '.join(datas)}). Confira e preencha.")
        elif datas:
            vv[nome_venc(imp).lower()] = datas[0]
    if "venctodas" in vv:
        calc = vencimento_das(comp)
        if vv["venctodas"] != calc:
            avisos.append(f"DAS: a guia vence em {vv['venctodas']} e o cálculo dava {calc}. Vale a data da guia.")
        vv["vencimento_das"] = vv["venctodas"]
    return vv, avisos


def variaveis_email(emp, comp, t=None):
    ant, prox = comp_mais(comp, -1), comp_mais(comp, 1)
    v = {"empresa": emp["nome"], "codigo": emp["codigo"] or "", "cnpj": emp["cnpj"] or "",
         "regime": emp["regime"] or "", "competencia": fmt_comp(comp), "competencia_anterior": fmt_comp(ant),
         "competencia_seguinte": fmt_comp(prox), "mes": MESES[int(comp[5:7]) - 1],
         "mes_anterior": MESES[int(ant[5:7]) - 1], "mes_seguinte": MESES[int(prox[5:7]) - 1], "ano": comp[:4],
         "hoje": datetime.now().strftime("%d/%m/%Y"),
         "usuario": g.user["nome"] if g.get("user") is not None else "", "pasta": emp["pasta"] or "",
         "escritorio": get_config("email_nome", ""), "vencimento_das": vencimento_das(comp),
         "das": "", "faturamento": "", "rbt12": "", "rbt12_externo": "", "aliquota": "", "finalizado_em": "",
         # para caminhos de anexos
         "aaaa": comp[:4], "mm": comp[5:7], "aa": comp[2:4],
         "aaaa_ant": ant[:4], "mm_ant": ant[5:7], "aa_ant": ant[2:4],
         "aaaa_prox": prox[:4], "mm_prox": prox[5:7], "aa_prox": prox[2:4]}
    r = db().execute("SELECT GROUP_CONCAT(u.nome, ', ') FROM usuario_empresa ue JOIN usuarios u ON u.id=ue.usuario_id "
                     "WHERE ue.empresa_id=? AND u.ativo=1", (emp["id"],)).fetchone()
    v["responsaveis"] = (r[0] if r else "") or ""
    if t is not None:
        v["finalizado_em"] = f_dt(t["finalizado_em"])[:10] if t["finalizado_em"] else ""
        if anexos_de(emp):
            p = painel_simples(emp, t, com_notas=False)
            v["das"] = "R$ " + f_brl(p["total"])
            v["faturamento"] = "R$ " + f_brl(p["receita_mes"])
            v["rbt12"] = "R$ " + f_brl(p["rbt12"])
            v["rbt12_externo"] = "R$ " + f_brl(p["rbt12_ext"]) if p["exportacao"] else ""
            v["aliquota"] = " / ".join(f"Anexo {c['anexo']}: {f_pct(c['aliquota_efetiva'])}" for c in p["calc"])
    return v


def aplica_vars(texto, v, escapar=False):
    def troca(m):
        k = m.group(1).lower()
        if k not in v:
            return m.group(0)
        return str(htmlmod.escape(v[k]) if escapar else v[k])
    return re.sub(r"\{(\w+)\}", troca, texto or "")


def vars_envio():
    agora_ = datetime.now()
    return {"cumprimento": cumprimento(agora_), "data_envio": agora_.strftime("%d/%m/%Y"),
            "hora_envio": agora_.strftime("%H:%M")}


def caminho_modelo(modelo, v, comp):
    """{pasta}\\simplesnacional\\AAAA\\MM-AAAA\\DAS MM-AAAA.pdf -> caminho da competência.
    Também: {aaaa_ant} {mm_ant} (competência anterior) e {aaaa_prox} {mm_prox} (seguinte)."""
    c = modelo.strip()
    # {aaaa} {mm} {aa} entre chaves também valem (maiúsculas ou minúsculas)
    for tok, val in (("aaaa", comp[:4]), ("aa", comp[2:4]), ("mm", comp[5:7])):
        c = re.sub(r"\{" + tok + r"\}", val, c, flags=re.I)
    c = aplica_vars(c, v)
    for tok, val in (("AAAA", comp[:4]), ("AA", comp[2:4]), ("MM", comp[5:7])):
        c = re.sub(rf"(?<![A-Za-z]){tok}(?![A-Za-z])", val, c)
    return c


def limpa_caminho(c):
    """Tira espaços e aspas que vêm ao copiar o caminho do Explorador ("Copiar como caminho")."""
    return (c or "").strip().strip('"').strip()


def caminho_pasta_notas(emp, comp):
    """v1.16: pasta de notas da empresa na competência (aceita AAAA, MM, AA, {pasta}, {aaaa_ant}...)."""
    if not (emp["pasta_notas"] or "").strip():
        return ""
    v = {"pasta": (emp["pasta"] or "").rstrip("\\/"), "codigo": emp["codigo"] or "", "empresa": emp["nome"] or "",
         "cnpj": emp["cnpj"] or ""}
    ant, prox = comp_mais(comp, -1), comp_mais(comp, 1)
    v.update({"aaaa_ant": ant[:4], "mm_ant": ant[5:7], "aaaa_prox": prox[:4], "mm_prox": prox[5:7]})
    return caminho_modelo(emp["pasta_notas"], v, comp)


def acesso_local():
    """O pedido veio do próprio computador onde o AsseCheck roda?"""
    ip = request.remote_addr or ""
    return ip.startswith("127.") or ip == "::1" or ip in ips_locais()


@app.route("/empresa/<int:empresa_id>/abrir/<tipo>", methods=["POST"])
@login_required
def abrir_pasta(empresa_id, tipo):
    """Botões "Abrir pasta" (notas da competência) e "Certificado". No computador do AsseCheck abre no
    Explorador; nos outros da rede devolve o caminho para copiar (o navegador não abre pastas do Windows)."""
    if tipo not in ("notas", "certificado"):
        abort(404)
    if not pode_acessar(empresa_id):
        abort(403)
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if emp is None:
        abort(404)
    caminho = caminho_pasta_notas(emp, comp_atual()) if tipo == "notas" else limpa_caminho(emp["certificado"])
    if not caminho:
        return {"ok": False, "configurar": url_for("admin_empresa", eid=empresa_id) + "#pastas"}
    existe = os.path.isdir(caminho) if tipo == "notas" else os.path.isfile(caminho)
    alvo, aviso = caminho, ""
    if not existe:
        pai = os.path.dirname(caminho.rstrip("\\/"))
        while pai and not os.path.isdir(pai) and os.path.dirname(pai) != pai:
            pai = os.path.dirname(pai)
        alvo = pai if pai and os.path.isdir(pai) else ""
        aviso = f"Não encontrado: {caminho}" + (f". Abrindo a pasta mais próxima que existe: {alvo}" if alvo else "")
    aberto = False
    if alvo and acesso_local() and os.name == "nt":
        try:
            import subprocess
            if os.path.isfile(alvo):
                subprocess.Popen(["explorer", "/select,", alvo])
            else:
                subprocess.Popen(["explorer", alvo])
            aberto = True
        except OSError:
            aberto = False
    return {"ok": True, "caminho": caminho, "alvo": alvo, "aberto": aberto, "existe": existe, "aviso": aviso}


EXT_PROIBIDAS = (".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".json", ".py", ".pyc", ".exe", ".bat", ".cmd",
                 ".ps1", ".vbs", ".lnk", ".log", ".key", ".pem", ".pfx", ".p12")


def anexo_permitido(caminho):
    """Um anexo nunca pode ser um arquivo do próprio sistema (banco, configuração, backups...) nem um
    executável/certificado. Os enviados pelo editor (pasta anexos_email) são permitidos."""
    try:
        real = os.path.normcase(os.path.realpath(caminho))
    except (OSError, ValueError):
        return False
    base = os.path.normcase(os.path.realpath(DATA_DIR))
    enviados = os.path.normcase(os.path.realpath(os.path.join(DATA_DIR, "anexos_email")))
    if real.startswith(enviados + os.sep):
        return not real.endswith(EXT_PROIBIDAS[:5])
    if real == base or real.startswith(base + os.sep):
        return False
    return not real.endswith(EXT_PROIBIDAS)


def acha_arquivos(modelos, emp, comp, origem):
    v = variaveis_email(emp, comp)
    achados, procurados = [], []
    for linha in (modelos or "").splitlines():
        if not linha.strip():
            continue
        c = caminho_modelo(linha, v, comp)
        procurados.append(c)
        lista = sorted(globmod.glob(c)) if any(x in c for x in "*?[") else ([c] if os.path.isfile(c) else [])
        if not lista and g.get("anexos_faltando") is not None:
            g.anexos_faltando.append({"caminho": c, "origem": origem})
        bloqueados = [a for a in lista if os.path.isfile(a) and not anexo_permitido(a)]
        if bloqueados and g.get("anexos_faltando") is not None:
            g.anexos_faltando.append({"caminho": c, "origem": f"{origem} (bloqueado: arquivo do sistema ou tipo não permitido)"})
        for arq in lista:
            if os.path.isfile(arq) and anexo_permitido(arq) and arq not in [a["caminho"] for a in achados]:
                achados.append({"caminho": arq, "nome": os.path.basename(arq), "origem": origem})
    return achados, procurados


def modelos_gerais(emp):
    """Modelos de anexo gerais: os da empresa, se preenchidos; senão os da configuração."""
    return emp["anexos_email"] if (emp["anexos_email"] or "").strip() else cfg_email()["email_anexos"]


def modelos_mensagem(emp, msg):
    r = db().execute("SELECT anexos FROM empresa_mensagem WHERE empresa_id=? AND mensagem_id=?",
                     (emp["id"], msg["id"])).fetchone()
    return r[0] if r and (r[0] or "").strip() else msg["anexos"]


def procura_anexos(emp, comp):
    return acha_arquivos(modelos_gerais(emp), emp, comp, "modelo")


def junta_enderecos(*listas):
    out = []
    for s_ in listas:
        for e_ in lista_enderecos(s_):
            if e_.lower() not in [x.lower() for x in out]:
                out.append(e_)
    return "; ".join(out)


def mensagens_visiveis(condicional=None):
    """Mensagens prontas que o usuário vê: as de todos e as dele."""
    sql = "SELECT * FROM email_mensagens WHERE (usuario_id IS NULL OR usuario_id=?)"
    if condicional is not None:
        sql += " AND condicional=?"
    args = [g.user["id"]] + ([1 if condicional else 0] if condicional is not None else [])
    return db().execute(sql + " ORDER BY usuario_id IS NOT NULL, ordem, titulo", args).fetchall()


def assinatura_do_usuario():
    a = g.user["assinatura"] if g.get("user") is not None else None
    return a if (a or "").strip() else cfg_email()["email_assinatura"]


def chave_cond(nome):
    """DIFAL == difal == 'DIFAL (guia)': compara pelo nome antes do parêntese."""
    return condicoes_mod.normaliza((nome or "").split("(")[0])


def condicoes_do_modelo():
    cfg = cfg_email()
    nomes = condicoes_mod.condicoes(cfg["email_assunto"], cfg["email_corpo"], assinatura_do_usuario())
    for m in mensagens_visiveis(condicional=True):
        if chave_cond(m["titulo"]) not in [chave_cond(n) for n in nomes]:
            nomes.append(m["titulo"])
    return nomes


def condicoes_pre_marcadas(t, emp, nomes):
    salvas = [r[0] for r in db().execute("SELECT nome FROM tarefa_condicoes WHERE tarefa_id=?", (t["id"],))]
    if salvas:
        base = {chave_cond(n) for n in salvas}
    else:
        ant = db().execute("SELECT tc.nome FROM tarefa_condicoes tc JOIN tarefas tt ON tt.id=tc.tarefa_id "
                           "WHERE tt.empresa_id=? AND tt.competencia=(SELECT MAX(t2.competencia) FROM tarefas t2 "
                           "JOIN tarefa_condicoes c2 ON c2.tarefa_id=t2.id WHERE t2.empresa_id=? AND t2.competencia<?)",
                           (emp["id"], emp["id"], t["competencia"])).fetchall()
        base = {chave_cond(r[0]) for r in ant} | {chave_cond(n) for n in obrigacoes_da_empresa(emp["id"])}
        if emp["exportacao"]:
            base.add(chave_cond("Exportação"))
        if anexos_de(emp):
            base.add("DAS")
        for m in mensagens_visiveis(condicional=True):
            if m["auto_anexo"] and acha_arquivos(modelos_mensagem(emp, m), emp, t["competencia"], "")[0]:
                base.add(chave_cond(m["titulo"]))
    base |= {chave_cond(n) for n in impostos_dos_itens(t)}
    return [n for n in nomes if chave_cond(n) in base]


def rascunho_direto(t, emp):
    """Gera o rascunho sem perguntar nada: os impostos vêm do checklist (item ligado ao imposto marcado como
    Feito). Fora isso, só entram fatos do cadastro: Exportação e mensagens com anexo automático encontrado.
    Impostos da empresa sem item ligado no checklist ficam de fora e geram um aviso. Devolve o id do e-mail."""
    nomes = condicoes_do_modelo()
    if not nomes:
        return novo_rascunho(t, emp, [], {})
    vinculadas = {chave_cond(r[0]) for r in db().execute(
        f"SELECT DISTINCT ci.obrigacao FROM checklist_itens ci WHERE {aplica(':e', ':c')} "
        "AND COALESCE(ci.obrigacao,'')<>''", {"e": emp["id"], "c": t["competencia"]})}
    base = {chave_cond(n) for n in impostos_dos_itens(t)}
    if emp["exportacao"]:
        base.add(chave_cond("Exportação"))
    for m in mensagens_visiveis(condicional=True):
        if m["auto_anexo"] and chave_cond(m["titulo"]) not in vinculadas and \
                acha_arquivos(modelos_mensagem(emp, m), emp, t["competencia"], "")[0]:
            base.add(chave_cond(m["titulo"]))
    marcadas = [n for n in nomes if chave_cond(n) in base]
    sem_item = [n for n in obrigacoes_da_empresa(emp["id"])
                if chave_cond(n) in {chave_cond(x) for x in nomes} and chave_cond(n) not in vinculadas]
    if sem_item:
        flash("Sem item ligado no checklist (não entraram no e-mail): " + ", ".join(sem_item) +
              ". Para entrarem, ligue um item ao imposto em Cadastros > Modelos de checklist > \"Imposto no e-mail\".",
              "erro")
    por_cond, gerais = variaveis_extras(nomes, variaveis_email(emp, t["competencia"], t))
    faltam = sorted(set(gerais) | {v for n in marcadas for v in por_cond.get(n, [])})
    if faltam:
        flash("Preencha no rascunho: " + ", ".join("{" + v + "}" for v in faltam), "erro")
    return novo_rascunho(t, emp, marcadas, {})


def impostos_dos_itens(t):
    """Impostos ligados a itens do checklist marcados como Feito nesta competência."""
    return [r[0] for r in db().execute(
        "SELECT DISTINCT ci.obrigacao FROM tarefa_itens ti JOIN checklist_itens ci ON ci.id=ti.item_id "
        "WHERE ti.tarefa_id=? AND ti.status='ok' AND COALESCE(ci.obrigacao,'')<>''", (t["id"],))]


def anexos_obrigacoes(emp, comp, chaves):
    """Anexos que a empresa definiu para cada imposto, só dos impostos marcados no e-mail."""
    achados = []
    for r in db().execute("SELECT o.nome, eo.anexos FROM empresa_obrigacao eo JOIN obrigacoes o ON o.id=eo.obrigacao_id "
                          "WHERE eo.empresa_id=? AND COALESCE(eo.anexos,'')<>''", (emp["id"],)):
        if chave_cond(r[0]) in chaves:
            arqs, _ = acha_arquivos(r[1], emp, comp, f"imposto: {r[0]}")
            achados += arqs
    return achados


def variaveis_extras(nomes, v):
    """Variáveis que não existem no programa ({vencimento_difal}...): por condição e gerais."""
    conhecidas = set(v) | set(VARS_NO_ENVIO) | {"partes"} | chaves_venc()
    cfg = cfg_email()
    textos = [cfg["email_assunto"], cfg["email_corpo"], assinatura_do_usuario()]
    textos += [m["corpo"] or "" for m in mensagens_visiveis(condicional=True)]
    por_cond, dentro = {}, set()
    for tx in textos:
        for nome, trecho in condicoes_mod.trechos(tx):
            for var in re.findall(r"\{(\w+)\}", trecho):
                if var.lower() not in conhecidas:
                    por_cond.setdefault(chave_cond(nome), [])
                    if var.lower() not in por_cond[chave_cond(nome)]:
                        por_cond[chave_cond(nome)].append(var.lower())
                    dentro.add(var.lower())
    for m in mensagens_visiveis(condicional=True):
        for var in re.findall(r"\{(\w+)\}", m["corpo"] or ""):
            if var.lower() not in conhecidas:
                lst = por_cond.setdefault(chave_cond(m["titulo"]), [])
                if var.lower() not in lst:
                    lst.append(var.lower())
                dentro.add(var.lower())
    gerais = []
    for tx in textos[:3]:
        for var in re.findall(r"\{(\w+)\}", tx or ""):
            if var.lower() not in conhecidas and var.lower() not in dentro and var.lower() not in gerais:
                gerais.append(var.lower())
    return {n: por_cond.get(chave_cond(n), []) for n in nomes}, gerais


def monta_rascunho(t, emp, marcadas=None, extras=None):
    """Monta o conteúdo do rascunho pela configuração de e-mail atual (sem gravar)."""
    cfg = cfg_email()
    nomes = condicoes_do_modelo()
    if marcadas is None:
        marcadas = condicoes_pre_marcadas(t, emp, nomes)
    sem_das = das_fora(t, emp)  # v1.19: faturamento abaixo de R$ 10,00
    if sem_das:
        marcadas = [n for n in marcadas if chave_cond(n) != chave_cond("DAS")]
    chaves = {chave_cond(n) for n in marcadas}
    v = variaveis_email(emp, t["competencia"], t)
    v.update({k.lower(): x for k, x in (extras or {}).items()})
    g.anexos_faltando = []
    anexos, _ = procura_anexos(emp, t["competencia"])
    cc, cco = filtra_cond(cfg["email_cc"], chaves), filtra_cond(cfg["email_cco"], chaves)
    sugerido = para_sugerido(emp)
    para = filtra_cond(sugerido, chaves)  # v1.16: endereço da empresa pode ser condicional, como o Cc
    partes_html, usadas = "", []
    for msg in mensagens_visiveis(condicional=True):
        if chave_cond(msg["titulo"]) not in chaves:
            continue
        arqs, _ = acha_arquivos(modelos_mensagem(emp, msg), emp, t["competencia"], f"mensagem: {msg['titulo']}")
        partes_html += f'<div class="parte" data-parte="{msg["id"]}">{msg["corpo"] or ""}</div>'
        cc, cco = junta_enderecos(cc, filtra_cond(msg["cc"], chaves)), junta_enderecos(cco, filtra_cond(msg["cco"], chaves))
        para = junta_enderecos(para, filtra_cond(msg["para"], chaves))
        anexos += [a for a in arqs if a["caminho"] not in [x["caminho"] for x in anexos]]
        usadas.append(msg["titulo"])
    anexos += [a for a in anexos_obrigacoes(emp, t["competencia"], chaves)
               if a["caminho"] not in [x["caminho"] for x in anexos]]
    vv, avisos_venc = vencimentos_das_guias(anexos, t["competencia"])
    if sem_das:  # a guia do DAS também fica de fora
        tirar = [a for a in anexos if imposto_do_anexo(a, (a.get("guia") or {}).get("tipo")) == "DAS"]
        if tirar:
            anexos = [a for a in anexos if a not in tirar]
            vv = {k: x for k, x in vv.items() if k not in ("venctodas", "vencimento_das")}
            avisos_venc = [x for x in avisos_venc if not x.startswith("DAS")]
            flash("Faturamento abaixo de R$ 10,00: a guia do DAS não foi anexada (" +
                  ", ".join(a["nome"] for a in tirar) + ").", "ok")
    manuais = {k.lower() for k in (extras or {}) if (extras or {})[k]}
    v.update({k: x for k, x in vv.items() if k not in manuais})
    # v1.16: o rascunho é refeito a cada abertura, então {cumprimento}, {data_envio} e {hora_envio} já entram
    # com o horário de agora (e são conferidos de novo na hora do envio, se ficarem no texto)
    v_sem_envio = dict(v, **vars_envio())
    for a in avisos_venc:
        flash("Vencimento: " + a, "erro")
    # linhas condicionais: comparadas pela mesma chave (DIFAL == difal)
    marcadas_chave = [n for n in nomes if chave_cond(n) in chaves]
    corpo = cfg["email_corpo"] or ""
    corpo = corpo.replace("{partes}", partes_html) if "{partes}" in corpo else corpo + partes_html
    corpo = condicoes_mod.processa_html(corpo, marcadas_chave)
    corpo = aplica_vars(corpo, v_sem_envio, escapar=True)
    assinatura = assinatura_do_usuario()
    if assinatura:
        corpo += '<br><div class="assinatura">' + aplica_vars(
            condicoes_mod.processa_html(assinatura, marcadas_chave), v_sem_envio, True) + "</div>"
    assunto = aplica_vars(condicoes_mod.processa_texto(cfg["email_assunto"], marcadas_chave), v_sem_envio)
    sem_venc = sorted({x for x in re.findall(r"\{(vencto\w*)\}", assunto + corpo, re.I)}, key=str.lower)
    if sem_venc:
        flash("Sem vencimento lido da guia: " + ", ".join("{" + x + "}" for x in sem_venc) +
              ". Preencha no rascunho antes de enviar.", "erro")
    db().execute("DELETE FROM tarefa_condicoes WHERE tarefa_id=?", (t["id"],))
    db().executemany("INSERT OR IGNORE INTO tarefa_condicoes(tarefa_id, nome) VALUES(?,?)",
                     [(t["id"], n) for n in marcadas_chave])
    faltando = g.anexos_faltando
    g.anexos_faltando = None
    return {"para": para, "cc": cc, "cco": cco, "assunto": assunto, "corpo": limpa_html(corpo), "anexos": anexos,
            "avisos": faltando, "para_sugerido": sugerido, "marcadas": marcadas_chave,
            "extras": {k: x for k, x in (extras or {}).items() if x}}


def novo_rascunho(t, emp, marcadas=None, extras=None):
    r = monta_rascunho(t, emp, marcadas, extras)
    eid = db().execute(
        "INSERT INTO emails(tarefa_id, empresa_id, competencia, para, cc, cco, assunto, corpo, anexos, status, "
        "criado_em, criado_por, atualizado_em, atualizado_por, avisos, para_sugerido, editado, extras, montado_em) "
        "VALUES(?,?,?,?,?,?,?,?,?, 'rascunho', ?,?,?,?,?,?,0,?,?)",
        (t["id"], emp["id"], t["competencia"], r["para"], r["cc"], r["cco"], r["assunto"], r["corpo"],
         json.dumps(r["anexos"], ensure_ascii=False), agora(), g.user["id"], agora(), g.user["id"],
         json.dumps(r["avisos"], ensure_ascii=False), r["para_sugerido"],
         json.dumps(r["extras"], ensure_ascii=False), agora())).lastrowid
    log("Gerou rascunho de e-mail", emp["id"], t["competencia"],
        f"{len(r['anexos'])} anexo(s); teve: {', '.join(r['marcadas']) or 'nenhuma condição'}"
        + (f"; não encontrado: {'; '.join(f['caminho'] for f in r['avisos'])}" if r["avisos"] else "")
        + ("" if r["para"] else "; sem destinatário"))
    return eid


def remonta_rascunho(m):
    """v1.16: refaz o rascunho pela configuração atual (assunto, texto, assinatura, Para/Cc/Cco e anexos),
    com os mesmos impostos marcados. Usado ao abrir um rascunho que ninguém editou e no botão
    "Atualizar pela configuração"."""
    t = db().execute("SELECT * FROM tarefas WHERE id=?", (m["tarefa_id"],)).fetchone() if m["tarefa_id"] else None
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (m["empresa_id"],)).fetchone()
    if t is None or emp is None:
        return False
    marcadas = [r[0] for r in db().execute("SELECT nome FROM tarefa_condicoes WHERE tarefa_id=?", (t["id"],))]
    try:
        extras = json.loads(m["extras"] or "{}")
    except ValueError:
        extras = {}
    r = monta_rascunho(t, emp, marcadas, extras)
    db().execute("UPDATE emails SET para=?, cc=?, cco=?, assunto=?, corpo=?, anexos=?, avisos=?, para_sugerido=?, "
                 "editado=0, montado_em=? WHERE id=?",
                 (r["para"], r["cc"], r["cco"], r["assunto"], r["corpo"], json.dumps(r["anexos"], ensure_ascii=False),
                  json.dumps(r["avisos"], ensure_ascii=False), r["para_sugerido"], agora(), m["id"]))
    return True


def para_sugerido(emp):
    """Destinatário que o próximo rascunho traz: o último usado (v1.14) ou, se nunca enviou, o e-mail do cadastro."""
    return (emp["email"] or "") if emp["para_sugerido"] is None else emp["para_sugerido"]


def lembra_destinatarios(emp, dest, sugerido, chaves=None):
    """Depois do envio: guarda os endereços do Para na empresa e define o que vem no próximo rascunho.
    Se a pessoa tirou o endereço sugerido e digitou outro, o próximo vem vazio (muda a cada vez).
    v1.16: endereços condicionais ("x@y.com [DIFAL]") mantêm a condição; os que não entraram neste e-mail
    porque o imposto não teve continuam no próximo."""
    for e_ in dest:
        db().execute("INSERT INTO empresa_destinatarios(empresa_id, email, usado_em) VALUES(?,?,?) "
                     "ON CONFLICT(empresa_id, email) DO UPDATE SET usado_em=excluded.usado_em",
                     (emp["id"], e_, agora()))
    de_msgs = {x.lower() for (p,) in db().execute("SELECT para FROM email_mensagens WHERE para<>''")
               for x in lista_enderecos(p)}
    chaves = chaves or set()
    sug_cond = {e_.lower(): c for e_, c in enderecos_cond(sugerido) if "@" in e_}
    fora = [f"{e_} [{c}]" for e_, c in enderecos_cond(sugerido) if c and chave_cond(c) not in chaves]
    sug = [x for x, c in sug_cond.items() if not c or chave_cond(c) in chaves]
    enviados = [x.lower() for x in dest]
    tirou = [x for x in sug if x not in enviados]
    digitou = [x for x in dest if x.lower() not in sug_cond and x.lower() not in de_msgs]
    if tirou and digitou:
        prox = fora
    else:  # endereços que vieram de mensagem pronta voltam sozinhos quando a mensagem for usada
        prox = [x + (f" [{sug_cond[x.lower()]}]" if sug_cond.get(x.lower()) else "")
                for x in dest if x.lower() in sug_cond or x.lower() not in de_msgs] + fora
    db().execute("UPDATE empresas SET para_sugerido=? WHERE id=?", ("; ".join(prox), emp["id"]))


FATURAMENTO_MINIMO_DAS = 10.0


def das_fora(t, emp):
    """v1.19: empresa do Simples com faturamento do mês (na matriz, a soma com as filiais) abaixo de R$ 10,00:
    o DAS não entra no rascunho (nem a condição DAS, nem a guia do DAS)."""
    if not anexos_de(emp) or matriz_de(emp):
        return False
    p = painel_simples(emp, t, com_notas=False)
    return (p["receita_mes"] or 0) < FATURAMENTO_MINIMO_DAS


def impostos_a_pagar(t, emp):
    """v1.19: impostos que a empresa tem a pagar na competência: os itens do checklist ligados a imposto e
    marcados como Feito, mais o DAS quando a empresa é do Simples e o DAS deu valor (e o faturamento não ficou
    abaixo de R$ 10,00)."""
    imp = {chave_cond(i) for i in impostos_dos_itens(t)}
    if anexos_de(emp):
        if das_fora(t, emp):
            imp.discard(chave_cond("DAS"))
        elif (painel_simples(emp, t, com_notas=False)["total"] or 0) > 0:
            imp.add(chave_cond("DAS"))
    return imp


def obrigacoes_sem_item(t, emp):
    """Impostos cadastrados na empresa sem item ligado no checklist (não dá para saber se teve)."""
    vinculadas = {chave_cond(r[0]) for r in db().execute(
        f"SELECT DISTINCT ci.obrigacao FROM checklist_itens ci WHERE {aplica(':e', ':c')} "
        "AND COALESCE(ci.obrigacao,'')<>''", {"e": emp["id"], "c": t["competencia"]})}
    return [n for n in obrigacoes_da_empresa(emp["id"]) if chave_cond(n) not in vinculadas]


def motivo_sem_rascunho(t, emp):
    """v1.19: por que não gerar o rascunho ao finalizar (None = gera).
    Filial (mesma raiz de CNPJ, não é a matriz): o e-mail sai pela matriz.
    Nenhum imposto a pagar: não gera (se a empresa tem imposto sem item ligado no checklist, gera, porque não
    dá para saber)."""
    m = matriz_de(emp)
    if m:
        return f"filial: o e-mail sai pela matriz ({m['nome']})"
    if not impostos_a_pagar(t, emp) and not obrigacoes_sem_item(t, emp):
        return "nenhum imposto a pagar" + (" (faturamento abaixo de R$ 10,00, sem DAS)" if das_fora(t, emp) else "")
    return None


def rascunho_ao_finalizar(t):
    """Usado no lote (não dá para perguntar): gera com o que já vem marcado. Devolve 'sem_movimento' se pulou."""
    if cfg_email()["email_auto"] != "1":
        return None
    if db().execute("SELECT 1 FROM emails WHERE tarefa_id=? AND status<>'enviado'", (t["id"],)).fetchone():
        return None
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (t["empresa_id"],)).fetchone()
    motivo = motivo_sem_rascunho(t, emp)
    if motivo:
        log("Rascunho não gerado", emp["id"], t["competencia"], motivo)
        return "sem_movimento"
    return novo_rascunho(t, emp)


def email_ou_404(eid):
    m = db().execute("SELECT m.*, e.nome AS empresa, e.codigo, uc.nome AS criado_por_nome, "
                     "ue.nome AS enviado_por_nome FROM emails m LEFT JOIN empresas e ON e.id=m.empresa_id "
                     "LEFT JOIN usuarios uc ON uc.id=m.criado_por LEFT JOIN usuarios ue ON ue.id=m.enviado_por "
                     "WHERE m.id=?", (eid,)).fetchone()
    if m is None:
        abort(404)
    if not pode_acessar(m["empresa_id"], m["competencia"]):
        abort(403)
    return m


def pasta_anexos_email(eid):
    p = os.path.join(DATA_DIR, "anexos_email", str(eid))
    os.makedirs(p, exist_ok=True)
    return p


def enderecos_cond(s):
    """'a@x.com; carlos@x.com [DIFAL]' -> [('a@x.com', None), ('carlos@x.com', 'DIFAL')]"""
    return [(m.group(1), (m.group(2) or "").strip() or None)
            for m in re.finditer(r"([^\s;,\[\]]+)(?:\s*\[([^\]]*)\])?", s or "")]


def filtra_cond(s, chaves):
    """Só os endereços sem condição ou cuja condição (imposto) está marcada no e-mail."""
    return "; ".join(e for e, c in enderecos_cond(s) if not c or chave_cond(c) in chaves)


def lista_enderecos(s):
    s = re.sub(r"\[[^\]]*\]", " ", s or "")
    return [x.strip() for x in re.split(r"[;,\s]+", s) if x.strip()]


def texto_de_html(h):
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", h or "")
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\n{3,}", "\n\n", htmlmod.unescape(t)).strip()


def enviar_smtp(cfg, para, cc, assunto, corpo_html, anexos, cco=()):
    if not cfg["smtp_host"] or not cfg["email_remetente"]:
        raise RuntimeError("Configure o servidor de e-mail (SMTP) e o remetente em Cadastros > E-mail.")
    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = formataddr((cfg["email_nome"] or "", cfg["email_remetente"]))
    msg["To"] = ", ".join(para)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()
    msg.set_content(texto_de_html(corpo_html))
    msg.add_alternative(f'<html><body style="font-family:Arial,sans-serif;font-size:small">{corpo_html}</body></html>',
                        subtype="html")
    for a in anexos:
        if not anexo_permitido(a["caminho"]):
            raise ValueError(f"Anexo não permitido: {a['nome']}")
        with open(a["caminho"], "rb") as fh:
            dados = fh.read()
        tipo = (mimetypes.guess_type(a["nome"])[0] or "application/octet-stream").split("/", 1)
        msg.add_attachment(dados, maintype=tipo[0], subtype=tipo[1], filename=a["nome"])
    srv = conecta_smtp(cfg)
    try:
        srv.send_message(msg, to_addrs=list(para) + list(cc) + list(cco))
    finally:
        try:
            srv.quit()
        except Exception:
            pass


def conecta_smtp(cfg):
    """Abre a conexão com o servidor de envio e faz o login (sem enviar nada)."""
    porta = int(cfg["smtp_porta"] or (465 if cfg["smtp_seguranca"] == "ssl" else 587))
    if cfg["smtp_seguranca"] == "ssl":
        srv = smtplib.SMTP_SSL(cfg["smtp_host"], porta, timeout=30, context=ssl.create_default_context())
    else:
        srv = smtplib.SMTP(cfg["smtp_host"], porta, timeout=30)
    try:
        if cfg["smtp_seguranca"] == "starttls":
            srv.starttls(context=ssl.create_default_context())
        if cfg["smtp_usuario"]:
            srv.login(cfg["smtp_usuario"], cfg["smtp_senha"])
    except Exception:
        try:
            srv.close()
        except Exception:
            pass
        raise
    return srv


def n_rascunhos():
    if g.get("user") is None:
        return 0
    sql = "SELECT COUNT(*) FROM emails m WHERE m.status<>'enviado'"
    if pode("ver_todas"):
        return db().execute(sql).fetchone()[0]
    return db().execute(sql + " AND " + sql_minhas("m.empresa_id", "m.competencia", g.user["id"])).fetchone()[0]


@app.route("/emails")
@login_required
def emails():
    status = request.args.get("status", "abertos")
    todas = request.args.get("todas") == "1"
    sql = ("SELECT m.*, e.nome AS empresa, e.codigo, ue.nome AS enviado_por_nome FROM emails m "
           "LEFT JOIN empresas e ON e.id=m.empresa_id LEFT JOIN usuarios ue ON ue.id=m.enviado_por WHERE 1=1")
    args = []
    if not todas:
        sql += " AND m.competencia=?"
        args.append(comp_atual())
    if status == "abertos":
        sql += " AND m.status<>'enviado'"
    elif status == "enviados":
        sql += " AND m.status='enviado'"
    if not pode("ver_todas"):
        sql += " AND " + sql_minhas("m.empresa_id", "m.competencia", g.user["id"])
    rows = db().execute(sql + " ORDER BY m.id DESC LIMIT 500", args).fetchall()
    # v1.16: o contador do menu soma todas as competências; avisa quantos rascunhos estão em outras
    outras = []
    if not todas:
        q = ("SELECT m.competencia, COUNT(*) FROM emails m WHERE m.status<>'enviado' AND m.competencia<>?")
        a2 = [comp_atual()]
        if not pode("ver_todas"):
            q += " AND " + sql_minhas("m.empresa_id", "m.competencia", g.user["id"])
        outras = db().execute(q + " GROUP BY m.competencia ORDER BY m.competencia DESC", a2).fetchall()
    return render_template("emails.html", rows=rows, status=status, todas=todas, outras=outras)


@app.route("/empresa/<int:empresa_id>/email", methods=["GET", "POST"])
@login_required
def gerar_email(empresa_id):
    """Gera o rascunho direto pelo checklist (sem a janela "O que teve nesta competência?").
    Se já existe um rascunho não enviado, abre ele em vez de criar outro."""
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if emp is None:
        abort(404)
    if not pode_acessar(empresa_id):
        abort(403)
    t = get_tarefa(empresa_id, comp_atual())
    m_ = matriz_de(emp)
    if m_:  # v1.19: filial não gera rascunho; o e-mail sai pela matriz
        flash(f"Filial: o e-mail sai pela matriz ({m_['nome']}).", "erro")
        return redirect(url_for("tarefa", empresa_id=m_["id"]))
    if request.method == "POST":  # uso interno/testes: marcações explícitas (a tela foi retirada na 1.11)
        nomes = condicoes_do_modelo()
        por_cond, gerais = variaveis_extras(nomes, variaveis_email(emp, t["competencia"], t))
        marcadas = [n for n in nomes if request.form.get("c_" + chave_cond(n))]
        extras = {var: request.form.get(f"v_{var}", "").strip()
                  for var in set(gerais) | {v for n in marcadas for v in por_cond.get(n, [])}}
        eid = novo_rascunho(t, emp, marcadas, extras)
        db().commit()
        return redirect(url_for("email_editar", eid=eid))
    ja = db().execute("SELECT id FROM emails WHERE tarefa_id=? AND status<>'enviado' ORDER BY id DESC LIMIT 1",
                      (t["id"],)).fetchone()
    if ja and request.args.get("novo") != "1":
        flash("Já existe um rascunho desta competência. Para gerar de novo pelo checklist, exclua este rascunho "
              "ou use \"Gerar outro rascunho\" na empresa.", "ok")
        return redirect(url_for("email_editar", eid=ja[0]))
    eid = rascunho_direto(t, emp)
    db().commit()
    session["recem_gerado"] = eid
    flash("Rascunho gerado pelos impostos marcados no checklist.", "ok")
    return redirect(url_for("email_editar", eid=eid))


@app.route("/emails/<int:eid>", methods=["GET", "POST"])
@login_required
def email_editar(eid):
    m = email_ou_404(eid)
    anexos = json.loads(m["anexos"] or "[]")
    if request.method == "POST":
        acao = request.form.get("acao", "salvar")
        if m["status"] == "enviado" and acao != "copiar":
            flash("Este e-mail já foi enviado e não pode mais ser alterado. Use 'Nova cópia' para reenviar.", "erro")
            return redirect(url_for("email_editar", eid=eid))
        if acao == "copiar":
            nid = db().execute(
                "INSERT INTO emails(tarefa_id, empresa_id, competencia, para, cc, cco, assunto, corpo, anexos, status, "
                "criado_em, criado_por, atualizado_em, atualizado_por, para_sugerido) "
                "SELECT tarefa_id, empresa_id, competencia, para, cc, cco, assunto, corpo, anexos, 'rascunho', "
                "?,?,?,?, para "
                "FROM emails WHERE id=?", (agora(), g.user["id"], agora(), g.user["id"], eid)).lastrowid
            log("Copiou e-mail", m["empresa_id"], m["competencia"], f"Cópia do e-mail nº {eid}")
            db().commit()
            return redirect(url_for("email_editar", eid=nid))
        if acao == "atualizar":  # v1.16: descarta as edições e refaz pela configuração atual
            if remonta_rascunho(m):
                log("Atualizou rascunho pela configuração", m["empresa_id"], m["competencia"], f"E-mail nº {eid}")
                flash("Rascunho refeito pela configuração de e-mail atual.", "ok")
            db().commit()
            return redirect(url_for("email_editar", eid=eid))
        if acao == "excluir":
            db().execute("DELETE FROM emails WHERE id=?", (eid,))
            log("Excluiu rascunho de e-mail", m["empresa_id"], m["competencia"], m["assunto"])
            db().commit()
            flash("Rascunho excluído.", "ok")
            return redirect(url_for("emails"))
        para, cc = request.form.get("para", "").strip(), request.form.get("cc", "").strip()
        cco = request.form.get("cco", "").strip()
        assunto, corpo = request.form.get("assunto", "").strip(), limpa_html(request.form.get("corpo", ""))
        manter = set(request.form.getlist("manter_anexo"))
        anexos = [a for i, a in enumerate(anexos) if str(i) in manter]
        for f in request.files.getlist("novos_anexos"):
            if f and f.filename:
                nome = os.path.basename(f.filename.replace("\\", "/")).strip().strip(".")
                nome = re.sub(r'[<>:"|?*\x00-\x1f]', "_", nome) or "anexo"
                if nome.lower().endswith(EXT_PROIBIDAS[:5]):
                    flash(f"Arquivo {nome} não permitido como anexo.", "erro")
                    continue
                pasta = pasta_anexos_email(eid)
                raiz, ext = os.path.splitext(nome)
                destino, n = os.path.join(pasta, nome), 2
                while os.path.exists(destino):  # não sobrescreve um anexo com o mesmo nome
                    nome = f"{raiz} ({n}){ext}"
                    destino, n = os.path.join(pasta, nome), n + 1
                f.save(destino)
                anexos.append({"caminho": destino, "nome": nome, "origem": "enviado"})
        emp = db().execute("SELECT * FROM empresas WHERE id=?", (m["empresa_id"],)).fetchone()
        visiveis = {r["id"] for r in mensagens_visiveis()}
        for mid in {int(x) for x in request.form.getlist("anexos_msg") if x.isdigit()} & visiveis:
            msg = db().execute("SELECT * FROM email_mensagens WHERE id=?", (mid,)).fetchone()
            if msg is not None:
                arqs, _ = acha_arquivos(modelos_mensagem(emp, msg), emp, m["competencia"],
                                        f"mensagem: {msg['titulo']}")
                anexos += [a for a in arqs if a["caminho"] not in [x["caminho"] for x in anexos]]
        if acao == "procurar":
            g.anexos_faltando = []
            achados, procurados = procura_anexos(emp, m["competencia"])
            chaves = {chave_cond(r[0]) for r in db().execute("SELECT nome FROM tarefa_condicoes WHERE tarefa_id=?",
                                                              (m["tarefa_id"],))}
            achados += anexos_obrigacoes(emp, m["competencia"], chaves)
            procurados += [f["caminho"] for f in g.anexos_faltando]
            db().execute("UPDATE emails SET avisos=? WHERE id=?",
                         (json.dumps(g.anexos_faltando, ensure_ascii=False), eid))
            g.anexos_faltando = None
            novos = [a for a in achados if a["caminho"] not in [x["caminho"] for x in anexos]]
            anexos += novos
            flash(f"{len(novos)} anexo(s) novo(s) encontrado(s)." + ("" if procurados else
                  " Nenhum modelo de caminho configurado em Cadastros > E-mail."), "ok" if novos else "erro")
        editou = request.form.get("alterado") == "1" or acao == "procurar" or \
            any(f and f.filename for f in request.files.getlist("novos_anexos")) or request.form.getlist("anexos_msg")
        db().execute("UPDATE emails SET para=?, cc=?, cco=?, assunto=?, corpo=?, anexos=?, atualizado_em=?, "
                     "atualizado_por=?, editado=MAX(editado, ?) WHERE id=?",
                     (para, cc, cco, assunto, corpo, json.dumps(anexos, ensure_ascii=False), agora(), g.user["id"],
                      1 if editou else 0, eid))
        if acao == "enviar":
            faltando = [a["nome"] for a in anexos if not os.path.isfile(a["caminho"])]
            dest = lista_enderecos(para)
            if not dest:
                flash("Informe o destinatário (Para).", "erro")
            elif faltando:
                flash("Anexo(s) não encontrado(s) no disco: " + ", ".join(faltando), "erro")
            elif re.search(r"\{vencto\w*\}", assunto + corpo, re.I):
                flash("Preencha os vencimentos que ficaram sem valor (" + ", ".join(sorted(set(
                    re.findall(r"\{vencto\w*\}", assunto + corpo, re.I)))) + ") antes de enviar.", "erro")
            else:
                ve = vars_envio()  # {cumprimento}, {data_envio}, {hora_envio} pelo horário do envio
                assunto_env, corpo_env = aplica_vars(assunto, ve), aplica_vars(corpo, ve, escapar=True)
                db().commit()
                with ENVIO_LOCK:  # clique duplo / duas pessoas ao mesmo tempo: envia uma vez só
                    if db().execute("SELECT status FROM emails WHERE id=?", (eid,)).fetchone()[0] == "enviado":
                        flash("Este e-mail já foi enviado.", "erro")
                        return redirect(url_for("email_editar", eid=eid))
                    try:
                        conta = cfg_envio()
                        enviar_smtp(conta, dest, lista_enderecos(cc), assunto_env, corpo_env, anexos,
                                    lista_enderecos(cco))
                    except Exception as ex:  # noqa: BLE001 - mostra o erro do servidor de e-mail ao usuário
                        db().execute("UPDATE emails SET status='erro', erro=? WHERE id=?", (str(ex)[:500], eid))
                        log("Erro ao enviar e-mail", m["empresa_id"], m["competencia"], str(ex)[:300])
                        db().commit()
                        flash(f"Não foi possível enviar: {ex}", "erro")
                        return redirect(url_for("email_editar", eid=eid))
                    db().execute("UPDATE emails SET status='enviado', erro=NULL, enviado_em=?, enviado_por=?, "
                                 "assunto_enviado=?, corpo_enviado=? WHERE id=?",
                                 (agora(), g.user["id"], assunto_env, corpo_env, eid))
                    lembra_destinatarios(emp, dest, m["para_sugerido"] if m["para_sugerido"] is not None
                                         else (emp["email"] or ""), {chave_cond(r[0]) for r in db().execute(
                                             "SELECT nome FROM tarefa_condicoes WHERE tarefa_id=?",
                                             (m["tarefa_id"] or 0,))})
                    log("Enviou e-mail", m["empresa_id"], m["competencia"],
                        f"Para {', '.join(dest)}: {assunto_env} ({len(anexos)} anexo(s)) "
                        f"pela conta {conta['email_remetente']}")
                    db().commit()
                flash("E-mail enviado.", "ok")
                return redirect(url_for("email_editar", eid=eid))
        elif acao == "salvar":
            flash("Rascunho salvo.", "ok")
        db().commit()
        return redirect(url_for("email_editar", eid=eid))
    # v1.16: rascunho que ninguém editou é refeito a cada abertura (pega mudanças da configuração de e-mail)
    if m["status"] != "enviado" and not m["editado"] and comp_fechada(m["competencia"]) is None:
        if not session.pop("recem_gerado", None) == eid:  # acabou de ser gerado: não refaz de novo
            if remonta_rascunho(m):
                db().commit()
                m = email_ou_404(eid)
                anexos = json.loads(m["anexos"] or "[]")
    for a in anexos:
        a["existe"] = os.path.isfile(a["caminho"])
        a["tamanho"] = os.path.getsize(a["caminho"]) if a["existe"] else 0
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (m["empresa_id"],)).fetchone()
    t = db().execute("SELECT * FROM tarefas WHERE id=?", (m["tarefa_id"],)).fetchone() if m["tarefa_id"] else None
    v = {k: x for k, x in variaveis_email(emp, m["competencia"], t).items() if k not in VARS_NO_ENVIO}
    vv, avisos_venc = vencimentos_das_guias(anexos, m["competencia"])
    v.update(vv)
    v.update(vars_envio())
    chaves_m = {chave_cond(r[0]) for r in db().execute("SELECT nome FROM tarefa_condicoes WHERE tarefa_id=?",
                                                        (m["tarefa_id"] or 0,))}
    sem_venc = sorted(set(re.findall(r"\{vencto\w*\}", (m["assunto"] or "") + (m["corpo"] or ""), re.I))) \
        if m["status"] != "enviado" else []
    msgs = [{"id": r["id"], "titulo": r["titulo"], "corpo": aplica_vars(r["corpo"], v, True),
             "assunto": aplica_vars(r["assunto"], v),
             "para": filtra_cond(r["para"], chaves_m | {chave_cond(r["titulo"])}),
             "cc": filtra_cond(r["cc"], chaves_m | {chave_cond(r["titulo"])}),
             "cco": filtra_cond(r["cco"], chaves_m | {chave_cond(r["titulo"])}),
             "tem_anexos": bool((modelos_mensagem(emp, r) or "").strip())}
            for r in mensagens_visiveis()]
    ja = {a["caminho"] for a in anexos}
    nao_achados = [f for f in json.loads(m["avisos"] or "[]") if f["caminho"] not in ja] \
        if m["status"] != "enviado" else []
    usados = [r[0] for r in db().execute("SELECT email FROM empresa_destinatarios WHERE empresa_id=? "
                                         "ORDER BY usado_em DESC", (m["empresa_id"],))]
    if emp["email"]:
        usados += [x for x in lista_enderecos(emp["email"]) if x.lower() not in [u.lower() for u in usados]]
    return render_template("email.html", m=m, anexos=anexos, mensagens=msgs, nao_achados=nao_achados,
                           avisos_venc=avisos_venc if m["status"] != "enviado" else [], sem_venc=sem_venc,
                           assinatura=aplica_vars(assinatura_do_usuario(), v, True), usados=usados,
                           conta=cfg_envio()["email_remetente"], conta_propria=tem_conta_propria(g.user))


@app.route("/atualizacoes")
@login_required
def atualizacoes():
    """Consulta leve das telas abertas (v1.13): contadores do menu e se houve mudança feita por outra pessoa."""
    sql, args = "SELECT COALESCE(MAX(id), 0) FROM logs WHERE COALESCE(usuario_id, 0)<>?", [g.user["id"]]
    emp = request.args.get("empresa", "")
    if emp.isdigit():
        sql += " AND empresa_id=?"
        args.append(int(emp))
    return {"pedidos": n_pedidos_para(g.user["id"]), "rascunhos": n_rascunhos(),
            "mudanca": db().execute(sql, args).fetchone()[0]}


@app.route("/emails/<int:eid>/anexo/<int:i>")
@login_required
def email_anexo(eid, i):
    m = email_ou_404(eid)
    anexos = json.loads(m["anexos"] or "[]")
    if i >= len(anexos) or not os.path.isfile(anexos[i]["caminho"]) or not anexo_permitido(anexos[i]["caminho"]):
        abort(404)
    # sempre como download: um .html anexado não pode abrir como página dentro do sistema
    return send_file(anexos[i]["caminho"], as_attachment=True, download_name=anexos[i]["nome"],
                     mimetype="application/octet-stream")


@app.route("/admin/email", methods=["GET", "POST"])
@perm_required("config_email")
def admin_email():
    if request.method == "POST":
        acao = request.form.get("acao", "salvar")
        if acao == "salvar":
            for k in EMAIL_CFG:
                if k == "smtp_senha" and not request.form.get(k):
                    continue  # vazio = manter a senha atual
                if k == "email_auto":
                    set_config(k, "1" if request.form.get(k) else "0")
                    continue
                val = request.form.get(k, "")
                if k in ("email_corpo", "email_assinatura"):
                    val = limpa_html(val)
                set_config(k, val.strip() if k not in ("email_corpo", "email_assinatura") else val)
            log("Alterou configuração de e-mail")
            flash("Configuração de e-mail salva.", "ok")
        elif acao == "testar":
            cfg = cfg_email()
            try:
                enviar_smtp(cfg, [cfg["email_remetente"]], [], "AsseCheck - teste de e-mail",
                            "<p>Teste de envio do AsseCheck. Se você recebeu, está tudo certo.</p>" +
                            (cfg["email_assinatura"] or ""), [])
                flash(f"E-mail de teste enviado para {cfg['email_remetente']}.", "ok")
            except Exception as ex:  # noqa: BLE001
                flash(f"Falhou: {ex}", "erro")
        db().commit()
        return redirect(url_for("admin_email"))
    cfg = cfg_email()
    exemplo = None
    emp = db().execute("SELECT * FROM empresas WHERE ativa=1 ORDER BY id LIMIT 1").fetchone()
    if emp is not None and cfg["email_anexos"]:
        achados, procurados = procura_anexos(emp, comp_atual())
        exemplo = {"empresa": emp["nome"], "procurados": procurados, "achados": achados}
    return render_template("admin_email.html", cfg=cfg, exemplo=exemplo, VARIAVEIS=variaveis_lista())


@app.route("/mensagens", methods=["GET", "POST"])
@login_required
def mensagens():
    """Mensagens prontas e assinatura de cada usuário. Só o admin cria/edita as "para todos" e as dos outros."""
    admin = g.user["perfil"] == "admin"
    eu = g.user["id"]
    if request.method == "POST":
        acao = request.form.get("acao", "")
        mid = request.form.get("msg_id", "")
        atual = db().execute("SELECT * FROM email_mensagens WHERE id=?", (int(mid),)).fetchone() if mid.isdigit() else None
        if atual is not None and not (admin or atual["usuario_id"] == eu):
            abort(403)
        if acao == "assinatura":
            db().execute("UPDATE usuarios SET assinatura=? WHERE id=?", (limpa_html(request.form.get("assinatura", "")), eu))
            log("Alterou a própria assinatura de e-mail")
            flash("Assinatura salva.", "ok")
        elif acao in ("msg_nova", "msg_salvar"):
            titulo = request.form.get("titulo", "").strip()
            if admin:
                dono = None if request.form.get("para_todos") else (
                    atual["usuario_id"] if atual is not None and atual["usuario_id"] else eu)
            else:
                dono = eu
            campos = (titulo, request.form.get("assunto", "").strip(), limpa_html(request.form.get("corpo_msg", "")),
                      request.form.get("cc", "").strip(), request.form.get("cco", "").strip(),
                      request.form.get("anexos", "").strip(), 1 if request.form.get("condicional") else 0,
                      1 if request.form.get("auto_anexo") else 0,
                      int(request.form.get("ordem")) if (request.form.get("ordem") or "").isdigit() else 0, dono,
                      request.form.get("para", "").strip())
            quem = "para todos" if dono is None else "pessoal"
            if not titulo:
                flash("Informe o título da mensagem.", "erro")
            elif acao == "msg_nova":
                db().execute("INSERT INTO email_mensagens(titulo, assunto, corpo, cc, cco, anexos, condicional, "
                             "auto_anexo, ordem, usuario_id, para) VALUES(?,?,?,?,?,?,?,?,?,?,?)", campos)
                log("Criou mensagem pronta de e-mail", detalhe=f"{titulo} ({quem})")
                flash("Mensagem pronta criada.", "ok")
            elif atual is not None:
                db().execute("UPDATE email_mensagens SET titulo=?, assunto=?, corpo=?, cc=?, cco=?, anexos=?, "
                             "condicional=?, auto_anexo=?, ordem=?, usuario_id=?, para=? WHERE id=?",
                             campos + (atual["id"],))
                log("Alterou mensagem pronta de e-mail", detalhe=f"{titulo} ({quem})")
                flash("Mensagem pronta salva.", "ok")
        elif acao == "msg_excluir" and atual is not None:
            db().execute("DELETE FROM email_mensagens WHERE id=?", (atual["id"],))
            log("Excluiu mensagem pronta de e-mail", detalhe=atual["titulo"])
            flash("Mensagem pronta excluída.", "ok")
        db().commit()
        return redirect(url_for("mensagens"))
    sql = "SELECT m.*, u.nome AS dono FROM email_mensagens m LEFT JOIN usuarios u ON u.id=m.usuario_id"
    if admin:
        msgs = db().execute(sql + " ORDER BY m.usuario_id IS NOT NULL, u.nome, m.ordem, m.titulo").fetchall()
    else:
        msgs = db().execute(sql + " WHERE m.usuario_id IS NULL OR m.usuario_id=? ORDER BY m.usuario_id IS NOT NULL, "
                                  "m.ordem, m.titulo", (eu,)).fetchall()
    return render_template("mensagens.html", mensagens=msgs, admin=admin, conta_propria=tem_conta_propria(g.user),
                           conta_escritorio=cfg_email()["email_remetente"])


@app.route("/mensagens/servidor", methods=["POST"])
@login_required
def servidor_envio():
    """Conta de envio do próprio usuário (v1.14). Vazia = envia pela conta do escritório. A senha nunca volta à tela."""
    acao = request.form.get("acao", "salvar")
    f = {k: request.form.get(k, "").strip() for k in SMTP_USUARIO}
    f["smtp_senha"] = request.form.get("smtp_senha", "") or (g.user["smtp_senha"] or "")
    if not f["email_remetente"] and "@" in f["smtp_usuario"]:
        f["email_remetente"] = f["smtp_usuario"]
    if acao == "testar":
        if not f["smtp_host"]:
            return {"ok": False, "msg": "Informe o servidor."}
        cfg = cfg_email()
        cfg.update(f)
        try:
            conecta_smtp(cfg).quit()
        except smtplib.SMTPAuthenticationError as ex:
            return {"ok": False, "msg": f"Usuário ou senha recusados pelo servidor ({ex.smtp_code})."}
        except socket.gaierror:
            return {"ok": False, "msg": "Servidor não encontrado. Confira o endereço (ex.: smtp.gmail.com)."}
        except (socket.timeout, TimeoutError, ConnectionRefusedError):
            return {"ok": False, "msg": "O servidor não respondeu. Confira a porta e a segurança (587 STARTTLS ou 465 SSL)."}
        except Exception as ex:  # noqa: BLE001 - devolve o erro do servidor para a pessoa ver
            return {"ok": False, "msg": f"Falhou: {ex}"[:400]}
        return {"ok": True, "msg": "Conexão e login OK."}
    if acao == "limpar":
        f = {k: "" for k in SMTP_USUARIO}
    elif f["smtp_host"] and not f["email_remetente"]:
        flash("Informe o e-mail do remetente da sua conta.", "erro")
        return redirect(url_for("mensagens"))
    db().execute("UPDATE usuarios SET " + ", ".join(f"{k}=?" for k in SMTP_USUARIO) + " WHERE id=?",
                 [f[k] for k in SMTP_USUARIO] + [g.user["id"]])
    log("Alterou a própria conta de envio de e-mail",
        detalhe=f"{f['email_remetente']} em {f['smtp_host']}" if f["smtp_host"] else "usa a conta do escritório")
    db().commit()
    flash("Servidor de envio salvo." if f["smtp_host"] else "Você volta a enviar pela conta do escritório.", "ok")
    return redirect(url_for("mensagens"))


# --------------------------------------------------------------------------
# Logs
# --------------------------------------------------------------------------
def consulta_logs(f):
    sql = ("SELECT l.*, u.nome AS usuario, e.nome AS empresa, e.codigo FROM logs l "
           "LEFT JOIN usuarios u ON u.id=l.usuario_id LEFT JOIN empresas e ON e.id=l.empresa_id WHERE 1=1")
    args = []
    if f["usuario"].isdigit():
        sql += " AND l.usuario_id=?"
        args.append(int(f["usuario"]))
    if f["empresa"]:
        sql += " AND (e.nome LIKE ? OR e.codigo LIKE ?)"
        args += [f"%{f['empresa']}%"] * 2
    if f["acao"]:
        sql += " AND l.acao LIKE ?"
        args.append(f"%{f['acao']}%")
    if f["de"]:
        sql += " AND l.criado_em>=?"
        args.append(f["de"] + " 00:00:00")
    if f["ate"]:
        sql += " AND l.criado_em<=?"
        args.append(f["ate"] + " 23:59:59")
    if f["competencia"]:
        sql += " AND l.competencia=?"
        args.append(f["competencia"])
    return sql, args


def get_config(chave, padrao=None):
    r = db().execute("SELECT valor FROM config WHERE chave=?", (chave,)).fetchone()
    return r[0] if r else padrao


def set_config(chave, valor):
    db().execute("INSERT INTO config(chave, valor) VALUES(?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
                 (chave, str(valor)))


def texto_log(rows):
    linhas = ["ASSECHECK - EXPORTAÇÃO DO LOG",
              f"Exportado em {datetime.now().strftime('%d/%m/%Y %H:%M:%S')} por {g.user['nome']}",
              f"{len(rows)} registro(s)", "=" * 100]
    for r in rows:
        partes = [f_dt(r["criado_em"]) + (r["criado_em"][-3:] if r["criado_em"] else ""), r["usuario"] or "—",
                  r["acao"]]
        if r["empresa_id"]:
            partes.append(f"Empresa: {(r['codigo'] + ' · ') if r['codigo'] else ''}{r['empresa'] or r['empresa_id']}")
        if r["competencia"]:
            partes.append(f"Comp.: {fmt_comp(r['competencia'])}")
        if r["detalhe"]:
            partes.append(r["detalhe"])
        if r["ip"]:
            partes.append(f"IP {r['ip']}")
        linhas.append(" | ".join(partes))
    return "\r\n".join(linhas) + "\r\n"


def csv_log(rows):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Data/hora", "Usuário", "Ação", "Código", "Empresa", "Competência", "Detalhe", "IP"])
    for r in rows:
        w.writerow(["" if v is None else v for v in
                    [r["criado_em"] and (f_dt(r["criado_em"]) + r["criado_em"][-3:]), r["usuario"], r["acao"],
                     r["codigo"], r["empresa"], fmt_comp(r["competencia"]), r["detalhe"], r["ip"]]])
    return buf.getvalue()


@app.route("/logs")
@perm_required("ver_logs")
def logs():
    f = {k: request.args.get(k, "").strip() for k in ("usuario", "empresa", "acao", "de", "ate", "competencia")}
    sql, args = consulta_logs(f)
    formato = request.args.get("exportar") or ("csv" if request.args.get("csv") else "")
    if formato in ("txt", "csv"):
        rows = db().execute(sql + " ORDER BY l.id", args).fetchall()
        ext = formato
        nome = f"log_assecheck_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{ext}"
        conteudo = texto_log(rows) if formato == "txt" else csv_log(rows)
        pasta = os.path.join(DATA_DIR, "logs_exportados")
        os.makedirs(pasta, exist_ok=True)
        with open(os.path.join(pasta, nome), "w", encoding="utf-8-sig", newline="") as fh:
            fh.write(conteudo)
        if is_admin():  # o que foi exportado pode ser apagado depois
            db().execute("DELETE FROM logs_exportados_ids")
            db().executemany("INSERT INTO logs_exportados_ids(log_id) VALUES(?)", [(r["id"],) for r in rows])
            set_config("log_exportado_arquivo", nome)
            set_config("log_exportado_em", agora())
        filtrado = any(f.values())
        log(f"Exportou log ({formato.upper()})",
            detalhe=f"{len(rows)} registro(s){' (com filtros)' if filtrado else ''} → logs_exportados\\{nome}")
        db().commit()
        mime = "text/plain; charset=utf-8" if formato == "txt" else "text/csv; charset=utf-8"
        return Response(conteudo.encode("utf-8-sig"), mimetype=mime,
                        headers={"Content-Disposition": f"attachment; filename={nome}"})
    rows = db().execute(sql + " ORDER BY l.id DESC LIMIT 1000", args).fetchall()
    usuarios = db().execute("SELECT * FROM usuarios ORDER BY apagado, nome").fetchall()
    acoes = [r[0] for r in db().execute("SELECT DISTINCT acao FROM logs ORDER BY acao").fetchall()]
    n_apagaveis = db().execute("SELECT COUNT(*) FROM logs WHERE id IN (SELECT log_id FROM logs_exportados_ids)"
                               ).fetchone()[0] if is_admin() else 0
    return render_template("logs.html", rows=rows, f=f, usuarios=usuarios, acoes=acoes, n_apagaveis=n_apagaveis,
                           exportado_arquivo=get_config("log_exportado_arquivo", ""),
                           exportado_em=get_config("log_exportado_em", ""), log_so_admin=log_so_admin())


@app.route("/logs/apagar", methods=["POST"])
@admin_required
def logs_apagar():
    # congela o tempo das empresas em aberto (ele é calculado pelos logs) antes de apagar
    for t in db().execute("SELECT * FROM tarefas WHERE status<>'concluida' AND iniciado_em IS NOT NULL").fetchall():
        db().execute("UPDATE tarefas SET tempo_acumulado=?, reaberto_em=? WHERE id=?", (tempo_seg(t) or 0, agora(), t["id"]))
    n = db().execute("DELETE FROM logs WHERE id IN (SELECT log_id FROM logs_exportados_ids)").rowcount
    db().execute("DELETE FROM logs_exportados_ids")
    if not n:
        flash("Exporte o log (TXT ou CSV) antes de apagar.", "erro")
        return redirect(url_for("logs"))
    arq = get_config("log_exportado_arquivo", "")
    log("Apagou o log", detalhe=f"{n} registro(s) apagado(s), exportados antes em logs_exportados\\{arq}")
    db().commit()
    flash(f"{n} registro(s) apagado(s). A cópia está em logs_exportados\\{arq}.", "ok")
    return redirect(url_for("logs"))


@app.route("/logs/config", methods=["POST"])
@admin_required
def logs_config():
    so_admin = "1" if request.form.get("log_so_admin") else "0"
    set_config("log_so_admin", so_admin)
    log("Alterou acesso ao log", detalhe="Somente administradores" if so_admin == "1" else
        "Usuários com a permissão 'Ver logs'")
    db().commit()
    flash("Acesso ao log atualizado.", "ok")
    return redirect(url_for("logs"))


def csv_response(nome, cab, linhas):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(cab)
    for l in linhas:
        w.writerow(["" if v is None else v for v in l])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={nome}"})


# --------------------------------------------------------------------------
# Supervisor: cadastros
# --------------------------------------------------------------------------
def perfis_permitidos():
    """Administrador cria qualquer perfil; quem tem a permissão 'usuarios' (sem ser admin) só cria Usuário."""
    return list(PERFIS) if is_admin() else ["usuario"]


def gravar_permissoes(uid, perms):
    db().execute("DELETE FROM usuario_permissao WHERE usuario_id=?", (uid,))
    for p in perms:
        db().execute("INSERT OR IGNORE INTO usuario_permissao VALUES(?,?)", (uid, p))


@app.route("/admin/usuarios", methods=["GET", "POST"])
@perm_required("usuarios")
def admin_usuarios():
    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        lg = request.form.get("login", "").strip()
        senha = request.form.get("senha", "")
        perfil = request.form.get("perfil", "usuario")
        if perfil not in perfis_permitidos():
            perfil = "usuario"
        if not nome or not lg or len(senha) < 4:
            flash("Preencha nome, login e uma senha inicial de pelo menos 4 caracteres.", "erro")
        elif db().execute("SELECT 1 FROM usuarios WHERE login=?", (lg,)).fetchone():
            flash("Já existe um usuário com esse login.", "erro")
        else:
            uid = db().execute("INSERT INTO usuarios(nome, login, senha_hash, perfil, trocar_senha, criado_em) "
                               "VALUES(?,?,?,?,1,?)", (nome, lg, generate_password_hash(senha), perfil,
                                                       agora())).lastrowid
            gravar_permissoes(uid, PERM_PADRAO.get(perfil, []))
            log("Criou usuário", detalhe=f"{nome} ({lg}) - {PERFIS[perfil]}")
            db().commit()
            flash(f"Usuário {nome} criado com as permissões padrão de {PERFIS[perfil]}. "
                  "Ele deverá trocar a senha no primeiro acesso.", "ok")
        return redirect(url_for("admin_usuarios"))
    rows = db().execute(
        "SELECT u.*, (SELECT COUNT(*) FROM usuario_empresa ue JOIN empresas e ON e.id=ue.empresa_id AND e.ativa=1 "
        "WHERE ue.usuario_id=u.id) AS n_empresas, (SELECT GROUP_CONCAT(permissao, ',') FROM usuario_permissao p "
        "WHERE p.usuario_id=u.id) AS perms FROM usuarios u WHERE u.apagado=0 ORDER BY u.ativo DESC, u.nome").fetchall()
    return render_template("admin_usuarios.html", rows=rows, perfis=perfis_permitidos(),
                           NOMES_PERM=dict(PERMISSOES))


@app.route("/admin/usuarios/<int:uid>", methods=["GET", "POST"])
@perm_required("usuarios")
def admin_usuario(uid):
    u = db().execute("SELECT * FROM usuarios WHERE id=? AND apagado=0", (uid,)).fetchone()
    if u is None:
        abort(404)
    if u["perfil"] in ("admin", "supervisor") and not is_admin() and uid != g.user["id"]:
        abort(403)  # supervisor e administrador só o Administrador edita
    if request.method == "POST":
        nome = request.form.get("nome", "").strip() or u["nome"]
        perfil = request.form.get("perfil", u["perfil"])
        if perfil not in perfis_permitidos():
            perfil = u["perfil"]
        ativo = 1 if request.form.get("ativo") else 0
        if uid == g.user["id"] and (perfil != u["perfil"] or not ativo):
            flash("Você não pode mudar o seu próprio perfil nem se desativar.", "erro")
            return redirect(url_for("admin_usuario", uid=uid))
        if u["perfil"] == "admin" and (perfil != "admin" or not ativo) and db().execute(
                "SELECT COUNT(*) FROM usuarios WHERE perfil='admin' AND ativo=1").fetchone()[0] <= 1:
            flash("É preciso ter pelo menos um Administrador ativo.", "erro")
            return redirect(url_for("admin_usuario", uid=uid))
        senha = request.form.get("senha", "")
        if senha and uid == g.user["id"] and not is_admin():
            senha = ""  # a própria senha se troca em "Senha"
        if senha and len(senha) < 4:
            flash("Senha muito curta (mínimo 4).", "erro")
            return redirect(url_for("admin_usuario", uid=uid))
        db().execute("UPDATE usuarios SET nome=?, perfil=?, ativo=? WHERE id=?", (nome, perfil, ativo, uid))
        if senha:
            db().execute("UPDATE usuarios SET senha_hash=?, trocar_senha=1 WHERE id=?",
                         (generate_password_hash(senha), uid))
        detalhe_perm = ""
        if is_admin() and perfil != "admin":
            antes = {r[0] for r in db().execute("SELECT permissao FROM usuario_permissao WHERE usuario_id=?",
                                                (uid,)).fetchall()}
            if request.form.get("padrao_perfil"):
                novas = set(PERM_PADRAO.get(perfil, []))
            else:
                validas = {p for p, _ in PERMISSOES}
                novas = {p for p in request.form.getlist("perms") if p in validas}
            if novas != antes:
                gravar_permissoes(uid, novas)
                nomes = dict(PERMISSOES)
                partes = [f"+{nomes.get(p, p)}" for p in sorted(novas - antes)] + [f"-{nomes.get(p, p)}" for p in sorted(antes - novas)]
                detalhe_perm = "; permissões: " + ", ".join(partes)
        elif perfil != u["perfil"] and not is_admin():
            gravar_permissoes(uid, PERM_PADRAO.get(perfil, []))
            detalhe_perm = "; permissões padrão do novo perfil"
        antigas_e = {r[0] for r in db().execute("SELECT empresa_id FROM usuario_empresa WHERE usuario_id=?",
                                                (uid,)).fetchall()}
        novas_e = {int(i) for i in request.form.getlist("empresas") if i.isdigit()} if pode_atribuir() else antigas_e
        for e in novas_e - antigas_e:
            db().execute("INSERT OR IGNORE INTO usuario_empresa(usuario_id, empresa_id) VALUES(?,?)", (uid, e))
        for e in antigas_e - novas_e:
            db().execute("DELETE FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?", (uid, e))
        log("Alterou usuário", detalhe=f"{nome}: perfil={PERFIS[perfil]}, ativo={'sim' if ativo else 'não'}, "
            f"+{len(novas_e - antigas_e)} / -{len(antigas_e - novas_e)} empresas"
            + (", senha redefinida" if senha else "") + detalhe_perm)
        db().commit()
        flash("Usuário salvo.", "ok")
        return redirect(url_for("admin_usuario", uid=uid))
    emps = db().execute(
        "SELECT e.*, EXISTS(SELECT 1 FROM usuario_empresa WHERE usuario_id=? AND empresa_id=e.id) AS marcada "
        "FROM empresas e WHERE e.ativa=1 ORDER BY CAST(e.codigo AS INTEGER), e.codigo, e.nome", (uid,)).fetchall()
    perms_u = {r[0] for r in db().execute("SELECT permissao FROM usuario_permissao WHERE usuario_id=?",
                                          (uid,)).fetchall()}
    return render_template("admin_usuario.html", u=u, emps=emps, perms_u=perms_u, PERMISSOES=PERMISSOES,
                           perfis=perfis_permitidos())


@app.route("/admin/usuarios/<int:uid>/apagar", methods=["POST"])
@perm_required("usuarios")
def admin_usuario_apagar(uid):
    u = db().execute("SELECT * FROM usuarios WHERE id=? AND apagado=0", (uid,)).fetchone()
    if u is None:
        abort(404)
    if u["perfil"] == "admin" and not is_admin():
        abort(403)
    if uid == g.user["id"]:
        flash("Você não pode apagar o seu próprio usuário.", "erro")
        return redirect(url_for("admin_usuario", uid=uid))
    if u["perfil"] == "admin" and db().execute(
            "SELECT COUNT(*) FROM usuarios WHERE perfil='admin' AND ativo=1 AND apagado=0 AND id<>?",
            (uid,)).fetchone()[0] == 0:
        flash("É preciso ter pelo menos um Administrador ativo.", "erro")
        return redirect(url_for("admin_usuario", uid=uid))
    # Exclusão lógica: o histórico (logs, tarefas finalizadas) continua mostrando o nome.
    db().execute("UPDATE usuarios SET apagado=1, ativo=0, login=? WHERE id=?",
                 (f"{u['login']}~apagado{uid}", uid))
    db().execute("DELETE FROM usuario_empresa WHERE usuario_id=?", (uid,))
    db().execute("DELETE FROM usuario_permissao WHERE usuario_id=?", (uid,))
    db().execute("UPDATE pedidos_reabertura SET status='recusado', resolvido_em=?, resposta='Destinatário apagado; peça a outra pessoa.' WHERE destinatario_id=? AND status='pendente'", (agora(), uid))
    log("Apagou usuário", detalhe=f"{u['nome']} ({u['login']}) - {PERFIS[u['perfil']]}")
    db().commit()
    flash(f"Usuário {u['nome']} apagado. O histórico dele continua nos logs.", "ok")
    return redirect(url_for("admin_usuarios"))


@app.route("/admin/empresas", methods=["GET", "POST"])
@login_required
def admin_empresas():
    geral = pode("empresas")
    if request.method == "POST":
        acao = request.form.get("acao")
        if acao in ("obrigacao_nova", "obrigacao_salvar") and not geral:
            abort(403)
        if acao == "nova":
            nome = request.form.get("nome", "").strip()
            if not nome:
                flash("Informe o nome da empresa.", "erro")
            else:
                cur = db().execute("INSERT INTO empresas(codigo, nome, cnpj, regime, anexos, exportacao, email, "
                                   "criado_em, cidade, uf) VALUES(?,?,?,?,?,?,?,?,?,?)",
                                   (request.form.get("codigo", "").strip(), nome,
                                    request.form.get("cnpj", "").strip(), request.form.get("regime", "").strip(),
                                    anexos_do_form(), 1 if request.form.get("exportacao") else 0,
                                    request.form.get("email", "").strip(), agora(),
                                    request.form.get("cidade", "").strip(),
                                    request.form.get("uf", "").strip().upper()[:2]))
                resp = [int(u) for u in request.form.getlist("responsaveis") if u.isdigit()] if pode_atribuir() else []
                for uid in (resp or [g.user["id"]]):
                    db().execute("INSERT OR IGNORE INTO usuario_empresa VALUES(?,?)", (uid, cur.lastrowid))
                mod = request.form.get("modelo_id", "1")
                if mod.isdigit() and int(mod) != 1:
                    db().execute("INSERT INTO empresa_modelo(empresa_id, modelo_id, desde) VALUES(?,?,'0000-00')",
                                 (cur.lastrowid, int(mod)))
                salvar_obrigacoes(cur.lastrowid, ids_do_form("obrigacoes"))
                log("Criou empresa", cur.lastrowid, detalhe=nome)
                flash(f"Empresa {nome} criada.", "ok")
        elif acao == "importar":
            n, erros = importar_empresas(request.form.get("texto", ""))
            flash(f"{n} empresa(s) importada(s)/atualizada(s)." + (f" Linhas ignoradas: {erros}" if erros else ""),
                  "ok" if n else "erro")
        elif acao == "obrigacao_nova":
            nome = request.form.get("nome_obrigacao", "").strip()
            if nome and not db().execute("SELECT 1 FROM obrigacoes WHERE nome=?", (nome,)).fetchone():
                db().execute("INSERT INTO obrigacoes(nome, ordem) VALUES(?, (SELECT COALESCE(MAX(ordem),0)+10 "
                             "FROM obrigacoes))", (nome,))
                log("Criou obrigação", detalhe=nome)
                flash(f"Obrigação {nome} criada.", "ok")
        elif acao == "obrigacao_salvar":
            for o in obrigacoes_lista():
                novo = request.form.get(f"obr_{o['id']}", "").strip()
                if request.form.get(f"obr_apagar_{o['id']}"):
                    db().execute("DELETE FROM obrigacoes WHERE id=?", (o["id"],))
                    log("Apagou obrigação", detalhe=o["nome"])
                elif novo and novo != o["nome"]:
                    db().execute("UPDATE obrigacoes SET nome=? WHERE id=?", (novo, o["id"]))
                    db().execute("UPDATE tarefa_condicoes SET nome=? WHERE nome=?", (novo, o["nome"]))
                    log("Renomeou obrigação", detalhe=f"{o['nome']} → {novo}")
            flash("Obrigações salvas.", "ok")
        elif acao == "lote" and request.form.get("op") == "apagar":
            ids = [int(i) for i in request.form.getlist("ids") if i.isdigit() and pode_editar_empresa(int(i))]
            ids = [r[0] for r in db().execute(f"SELECT id FROM empresas WHERE ativa=0 AND id IN "
                                              f"({','.join('?' * len(ids))})", ids)] if ids else []
            if request.form.get("confirma", "").strip().upper() != "APAGAR":
                flash("Para apagar, digite APAGAR na confirmação.", "erro")
            elif not ids:
                flash("Selecione empresas inativas para apagar (empresas ativas precisam ser inativadas antes).", "erro")
            else:
                try:
                    n, arq = apagar_empresas(ids)
                    flash(f"{n} empresa(s) apagada(s). Backup do banco antes de apagar: {arq}", "ok")
                except Exception as ex:  # noqa: BLE001
                    db().rollback()
                    flash(f"Nada foi apagado: não foi possível fazer o backup do banco ({ex}).", "erro")
        elif acao == "lote":
            ids = [int(i) for i in request.form.getlist("ids") if i.isdigit() and pode_editar_empresa(int(i))]
            op = request.form.get("op")
            uid = request.form.get("usuario_id", "")
            n = 0
            for i in ids:
                if op == "ativar":
                    n += db().execute("UPDATE empresas SET ativa=1 WHERE id=? AND ativa=0", (i,)).rowcount
                elif op == "inativar":
                    n += db().execute("UPDATE empresas SET ativa=0 WHERE id=? AND ativa=1", (i,)).rowcount
                elif op == "atribuir" and uid.isdigit() and pode_atribuir():
                    n += db().execute("INSERT OR IGNORE INTO usuario_empresa VALUES(?,?)", (int(uid), i)).rowcount
                elif op == "desatribuir" and uid.isdigit() and pode_atribuir():
                    n += db().execute("DELETE FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?",
                                      (int(uid), i)).rowcount
                elif op == "modelo" and request.form.get("modelo_lote", "").isdigit():
                    n += 1 if definir_modelo(i, int(request.form.get("modelo_lote")), comp_atual()) else 0
                elif op == "regime":
                    n += db().execute("UPDATE empresas SET regime=? WHERE id=?",
                                      (request.form.get("regime_lote", "").strip(), i)).rowcount
            if n:
                log("Cadastro de empresas em lote", detalhe=f"{op}: {n} empresa(s)")
            flash(f"Alteração em lote aplicada em {n} empresa(s).", "ok" if n else "erro")
        db().commit()
        return redirect(url_for("admin_empresas", **request.args.to_dict()))
    q = request.args.get("q", "").strip()
    mostrar = request.args.get("mostrar", "ativas")
    sql = ("SELECT e.*, (SELECT GROUP_CONCAT(u.nome, ', ') FROM usuario_empresa ue JOIN usuarios u "
           "ON u.id=ue.usuario_id WHERE ue.empresa_id=e.id AND u.ativo=1) AS responsaveis FROM empresas e WHERE 1=1")
    args = []
    if mostrar == "ativas":
        sql += " AND e.ativa=1"
    elif mostrar == "inativas":
        sql += " AND e.ativa=0"
    elif mostrar == "sem_resp":
        sql += (" AND e.ativa=1 AND NOT EXISTS (SELECT 1 FROM usuario_empresa ue JOIN usuarios u ON "
                "u.id=ue.usuario_id WHERE ue.empresa_id=e.id AND u.ativo=1)")
    if not geral:
        sql += " AND e.id IN (SELECT empresa_id FROM usuario_empresa WHERE usuario_id=?)"
        args.append(g.user["id"])
    if q:
        sql += " AND (e.nome LIKE ? OR e.codigo LIKE ? OR e.cnpj LIKE ?)"
        args += [f"%{q}%"] * 3
    sql += " ORDER BY CAST(e.codigo AS INTEGER), e.codigo, e.nome"
    rows = db().execute(sql, args).fetchall()
    usuarios = db().execute("SELECT * FROM usuarios WHERE ativo=1 ORDER BY nome").fetchall()
    modelo_de = {r[0]: r[1] for r in db().execute(
        f"SELECT e.id, cm.nome FROM empresas e LEFT JOIN checklist_modelos cm ON cm.id={modelo_sql('e.id', ':c')}",
        {"c": comp_atual()})}
    obr_de = {}
    for r in db().execute("SELECT eo.empresa_id, o.nome FROM empresa_obrigacao eo JOIN obrigacoes o "
                          "ON o.id=eo.obrigacao_id ORDER BY o.ordem"):
        obr_de.setdefault(r[0], []).append(r[1])
    return render_template("admin_empresas.html", rows=rows, usuarios=usuarios, q=q, mostrar=mostrar,
                           ANEXOS=simples.ANEXOS, modelos=modelos_checklist(), obrigacoes=obrigacoes_lista(),
                           modelo_de=modelo_de, obr_de=obr_de, geral=geral)


def importar_empresas(texto):
    n, erros = 0, []
    for num, linha in enumerate(texto.splitlines(), start=1):
        linha = linha.strip()
        if not linha:
            continue
        sep = ";" if ";" in linha else ("\t" if "\t" in linha else ",")
        p = [c.strip() for c in linha.split(sep)]
        if num == 1 and p and p[0].lower() in ("codigo", "código", "cod"):
            continue
        p += [""] * (8 - len(p))
        codigo, nome, cnpj, regime, logins, anexos, exp, email = p[:8]
        anexos = ",".join(a for a in simples.ANEXOS
                          if a in [x.strip().upper() for x in anexos.replace("/", ",").replace("|", ",").split(",")])
        exp = 1 if exp.strip().lower() in ("s", "sim", "1", "x", "true") else (0 if exp.strip() else None)
        if not nome:
            erros.append(str(num))
            continue
        ex = None
        if codigo:
            ex = db().execute("SELECT id FROM empresas WHERE codigo=?", (codigo,)).fetchone()
        if ex and not pode_editar_empresa(ex["id"]):
            erros.append(f"{num} (código {codigo} é de outra pessoa)")
            continue
        if ex:
            eid = ex["id"]
            db().execute("UPDATE empresas SET nome=?, cnpj=COALESCE(NULLIF(?,''),cnpj), "
                         "regime=COALESCE(NULLIF(?,''),regime), anexos=COALESCE(NULLIF(?,''),anexos), "
                         "exportacao=COALESCE(?,exportacao), email=COALESCE(NULLIF(?,''),email) WHERE id=?",
                         (nome, cnpj, regime, anexos, exp, email, eid))
        else:
            eid = db().execute("INSERT INTO empresas(codigo, nome, cnpj, regime, anexos, exportacao, email, criado_em) "
                               "VALUES(?,?,?,?,?,?,?,?)",
                               (codigo, nome, cnpj, regime, anexos, exp or 0, email, agora())).lastrowid
            if not pode_atribuir() or not logins.strip():
                db().execute("INSERT OR IGNORE INTO usuario_empresa VALUES(?,?)", (g.user["id"], eid))
        for lg in ([x.strip() for x in logins.replace("/", ",").replace("|", ",").split(",") if x.strip()]
                   if pode_atribuir() else []):
            u = db().execute("SELECT id FROM usuarios WHERE login=?", (lg,)).fetchone()
            if u:
                db().execute("INSERT OR IGNORE INTO usuario_empresa VALUES(?,?)", (u["id"], eid))
        n += 1
    if n:
        log("Importou empresas", detalhe=f"{n} linha(s)")
    return n, ", ".join(erros)


@app.route("/admin/empresas/<int:eid>", methods=["GET", "POST"])
@login_required
def admin_empresa(eid):
    e = db().execute("SELECT * FROM empresas WHERE id=?", (eid,)).fetchone()
    if e is not None and request.method == "POST" and request.form.get("acao") == "destinatarios":
        if not pode_editar_empresa(eid):
            abort(403)
        tirar = [x for x in request.form.getlist("excluir") if x.strip()]
        for x in tirar:
            db().execute("DELETE FROM empresa_destinatarios WHERE empresa_id=? AND email=?", (eid, x))
        if tirar and e["para_sugerido"]:
            resto = [x + (f" [{c}]" if c else "") for x, c in enderecos_cond(e["para_sugerido"])
                     if "@" in x and x.lower() not in [t.lower() for t in tirar]]
            db().execute("UPDATE empresas SET para_sugerido=? WHERE id=?", ("; ".join(resto), eid))
        if tirar:
            log("Excluiu e-mails usados da empresa", eid, detalhe="; ".join(tirar))
            flash(f"{len(tirar)} e-mail(s) excluído(s) da lista.", "ok")
        db().commit()
        return redirect(url_for("admin_empresa", eid=eid))
    if e is None:
        abort(404)
    if not pode_editar_empresa(eid):
        abort(403)
    if request.method == "POST" and request.form.get("acao") == "apagar":  # v1.16
        if request.form.get("confirma", "").strip().upper() != "APAGAR":
            flash("Para apagar, digite APAGAR na confirmação.", "erro")
            return redirect(url_for("admin_empresa", eid=eid))
        try:
            n, arq = apagar_empresas([eid])
        except Exception as ex:  # noqa: BLE001
            db().rollback()
            flash(f"Nada foi apagado: não foi possível fazer o backup do banco ({ex}).", "erro")
            return redirect(url_for("admin_empresa", eid=eid))
        db().commit()
        flash(f"Empresa {e['nome']} apagada. Backup do banco antes de apagar: {arq}", "ok")
        return redirect(url_for("admin_empresas"))
    if request.method == "POST":
        nome = request.form.get("nome", "").strip() or e["nome"]
        anexos = anexos_do_form()
        exportacao = 1 if request.form.get("exportacao") else 0
        db().execute("UPDATE empresas SET codigo=?, nome=?, cnpj=?, regime=?, ativa=?, anexos=?, exportacao=?, "
                     "email=?, pasta=? WHERE id=?",
                     (request.form.get("codigo", "").strip(), nome, request.form.get("cnpj", "").strip(),
                      request.form.get("regime", "").strip(), 1 if request.form.get("ativa") else 0, anexos,
                      exportacao, request.form.get("email", "").strip(), request.form.get("pasta", "").strip(), eid))
        db().execute("UPDATE empresas SET anexos_email=? WHERE id=?", (request.form.get("anexos_email", "").strip(), eid))
        if "pasta_notas" in request.form:  # v1.16
            db().execute("UPDATE empresas SET certificado=?, pasta_notas=? WHERE id=?",
                         (limpa_caminho(request.form.get("certificado", "")),
                          limpa_caminho(request.form.get("pasta_notas", "")), eid))
        if (request.form.get("email", "").strip()) != (e["email"] or ""):
            # trocou o e-mail do cadastro: o próximo rascunho volta a vir com ele
            db().execute("UPDATE empresas SET para_sugerido=NULL WHERE id=?", (eid,))
        if "cidade" in request.form:
            db().execute("UPDATE empresas SET cidade=?, uf=?, sem_email=? WHERE id=?",
                         (request.form.get("cidade", "").strip(), request.form.get("uf", "").strip().upper()[:2],
                          1 if request.form.get("sem_email") else 0, eid))
        obr_antes = obrigacoes_da_empresa(eid)
        salvar_obrigacoes(eid, ids_do_form("obrigacoes"),
                          {o["id"]: request.form.get(f"obr_anexos_{o['id']}", "").strip() for o in obrigacoes_lista()})
        obr_depois = obrigacoes_da_empresa(eid)
        mod = request.form.get("modelo_id", "")
        mudou_modelo = mod.isdigit() and definir_modelo(eid, int(mod), comp_atual())
        for msg in db().execute("SELECT id FROM email_mensagens").fetchall():
            val = request.form.get(f"msg_anexos_{msg['id']}")
            if val is None:
                continue
            if val.strip():
                db().execute("INSERT INTO empresa_mensagem(empresa_id, mensagem_id, anexos) VALUES(?,?,?) "
                             "ON CONFLICT(empresa_id, mensagem_id) DO UPDATE SET anexos=excluded.anexos",
                             (eid, msg["id"], val.strip()))
            else:
                db().execute("DELETE FROM empresa_mensagem WHERE empresa_id=? AND mensagem_id=?", (eid, msg["id"]))
        antigos = {r[0] for r in db().execute("SELECT usuario_id FROM usuario_empresa WHERE empresa_id=?",
                                              (eid,)).fetchall()}
        novos = {int(i) for i in request.form.getlist("responsaveis") if i.isdigit()} if pode_atribuir() else antigos
        for u in novos - antigos:
            db().execute("INSERT OR IGNORE INTO usuario_empresa VALUES(?,?)", (u, eid))
        for u in antigos - novos:
            db().execute("DELETE FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?", (u, eid))
        log("Alterou empresa", eid, detalhe=f"{nome}; anexos: {anexos.replace(',', ', ') or 'nenhum'}; "
            f"exportação: {'sim' if exportacao else 'não'}"
            + (f"; obrigações: {', '.join(obr_depois) or 'nenhuma'}" if obr_antes != obr_depois else "")
            + (f"; modelo de checklist: {nome_modelo(int(mod))} a partir de {fmt_comp(comp_atual())}"
               if mudou_modelo else ""))
        db().commit()
        flash("Empresa salva." + (f" O novo modelo de checklist vale a partir de {fmt_comp(comp_atual())}."
                                  if mudou_modelo else ""), "ok")
        return redirect(url_for("admin_empresas"))
    usuarios = db().execute(
        "SELECT u.*, EXISTS(SELECT 1 FROM usuario_empresa WHERE empresa_id=? AND usuario_id=u.id) AS marcado "
        "FROM usuarios u WHERE u.ativo=1 ORDER BY u.nome", (eid,)).fetchall()
    msgs = db().execute(
        "SELECT m.*, em.anexos AS anexos_empresa FROM email_mensagens m LEFT JOIN empresa_mensagem em "
        "ON em.mensagem_id=m.id AND em.empresa_id=? ORDER BY m.ordem, m.titulo", (eid,)).fetchall()
    destinatarios = db().execute("SELECT * FROM empresa_destinatarios WHERE empresa_id=? ORDER BY usado_em DESC",
                                 (eid,)).fetchall()
    return render_template("admin_empresa.html", e=e, usuarios=usuarios, ANEXOS=simples.ANEXOS,
                           destinatarios=destinatarios, para_proximo=para_sugerido(e),
                           pasta_notas_atual=caminho_pasta_notas(e, comp_atual()),
                           anexos_e=anexos_de(e), mensagens=msgs, anexos_gerais=cfg_email()["email_anexos"],
                           obrigacoes=obrigacoes_lista(), obr_e=obrigacoes_da_empresa(eid),
                           obr_anexos={r[0]: r[1] for r in db().execute(
                               "SELECT obrigacao_id, anexos FROM empresa_obrigacao WHERE empresa_id=?", (eid,))},
                           modelos=modelos_para_empresa(modelo_da_empresa(eid, comp_atual())),
                           modelo_e=modelo_da_empresa(eid, comp_atual()))


@app.route("/admin/checklist", methods=["GET", "POST"])
@perm_required("checklist_modelo")
def admin_checklist():
    comp = comp_atual()
    a_partir = f" a partir de {fmt_comp(comp)}"
    modelos = {m["id"]: m for m in modelos_checklist(so_ativos=False)}
    mid = request.values.get("modelo", "1")
    mid = int(mid) if mid.isdigit() and int(mid) in modelos else 1
    nome_m = modelos[mid]["nome"]
    if request.method == "POST":
        acao = request.form.get("acao")
        if acao == "novo_modelo":
            nome = request.form.get("nome", "").strip()
            if not nome:
                flash("Informe o nome do modelo.", "erro")
                return redirect(url_for("admin_checklist", modelo=mid))
            novo = db().execute("INSERT INTO checklist_modelos(nome) VALUES(?)", (nome,)).lastrowid
            base = request.form.get("copiar_de", "")
            n = 0
            if base.isdigit() and int(base) in modelos:
                for it in itens_modelo(comp, int(base)):
                    db().execute("INSERT INTO checklist_itens(ordem, grupo, descricao, desde, modelo_id) "
                                 "VALUES(?,?,?,?,?)", (it["ordem"], it["grupo"], it["descricao"], comp, novo))
                    n += 1
            log("Criou modelo de checklist", competencia=comp,
                detalhe=f"{nome}" + (f" (cópia de {modelos[int(base)]['nome']}, {n} itens)" if n else ""))
            db().commit()
            flash(f"Modelo {nome} criado.", "ok")
            return redirect(url_for("admin_checklist", modelo=novo))
        if acao == "renomear":
            nome = request.form.get("nome", "").strip()
            if nome and nome != nome_m:
                db().execute("UPDATE checklist_modelos SET nome=? WHERE id=?", (nome, mid))
                log("Renomeou modelo de checklist", detalhe=f"{nome_m} → {nome}")
                flash("Modelo renomeado.", "ok")
            db().commit()
            return redirect(url_for("admin_checklist", modelo=mid))
        if acao == "apagar" and mid != 1:
            usando = [r[0] for r in db().execute(
                "SELECT DISTINCT e.nome FROM empresa_modelo em JOIN empresas e ON e.id=em.empresa_id "
                "WHERE em.modelo_id=? ORDER BY e.nome", (mid,))]
            marcados = db().execute(
                "SELECT COUNT(*) FROM tarefa_itens ti JOIN checklist_itens ci ON ci.id=ti.item_id "
                "WHERE ci.modelo_id=?", (mid,)).fetchone()[0]
            if usando or marcados:
                flash(f"O modelo {nome_m} não pode ser apagado: " + (
                    f"já foi usado por {', '.join(usando)}." if usando else "já tem checklists marcados.")
                    + " Troque o modelo dessas empresas ou use Desativar.", "erro")
                return redirect(url_for("admin_checklist", modelo=mid))
            n = db().execute("DELETE FROM checklist_itens WHERE modelo_id=?", (mid,)).rowcount
            db().execute("DELETE FROM checklist_modelos WHERE id=?", (mid,))
            log("Apagou modelo de checklist", detalhe=f"{nome_m} ({n} itens)")
            db().commit()
            flash(f"Modelo {nome_m} apagado.", "ok")
            return redirect(url_for("admin_checklist"))
        if acao in ("desativar", "ativar") and mid != 1:
            db().execute("UPDATE checklist_modelos SET ativo=? WHERE id=?", (1 if acao == "ativar" else 0, mid))
            log("Desativou modelo de checklist" if acao == "desativar" else "Reativou modelo de checklist",
                detalhe=nome_m)
            db().commit()
            flash("Modelo atualizado.", "ok")
            return redirect(url_for("admin_checklist", modelo=mid))
        if acao == "salvar":
            mudou = []
            for it in itens_modelo(comp, mid):
                i = it["id"]
                if f"desc_{i}" not in request.form:
                    continue
                desc = request.form.get(f"desc_{i}", "").strip() or it["descricao"]
                ordem = request.form.get(f"ordem_{i}", "").strip()
                ordem = int(ordem) if ordem.lstrip("-").isdigit() else it["ordem"]
                grupo = request.form.get(f"grupo_{i}", "").strip()
                if not request.form.get(f"ativo_{i}"):
                    encerrar_item(it, comp)
                    mudou.append(f"removido: {it['descricao']}")
                    continue
                if ordem != it["ordem"]:
                    db().execute("UPDATE checklist_itens SET ordem=? WHERE id=?", (ordem, i))
                extra = (request.form.get(f"obr_{i}", it["obrigacao"] or "").strip(),
                         request.form.get(f"link_{i}", it["link"] or "").strip(),
                         request.form.get(f"linktxt_{i}", it["link_texto"] or "").strip())
                if extra != ((it["obrigacao"] or ""), (it["link"] or ""), (it["link_texto"] or "")):
                    db().execute("UPDATE checklist_itens SET obrigacao=?, link=?, link_texto=? WHERE id=?", extra + (i,))
                    mudou.append(f"{it['descricao']}: " + "; ".join(
                        x for x in [f"imposto {extra[0] or 'nenhum'}" if extra[0] != (it["obrigacao"] or "") else "",
                                    f"link {extra[1] or 'nenhum'}" if extra[1:] != ((it["link"] or ""),
                                                                                  (it["link_texto"] or "")) else ""] if x))
                if desc != it["descricao"] or grupo != (it["grupo"] or ""):
                    nova_versao_item(it, comp, desc, grupo)
                    mudou.append(f"{it['descricao']} → {desc}" if desc != it["descricao"]
                                 else f"{desc}: grupo {grupo}")
            if mudou:
                log("Alterou modelo do checklist", competencia=comp,
                    detalhe=f"{nome_m}: " + "; ".join(mudou) + a_partir)
            flash(f"Modelo do checklist salvo{a_partir}. Competências anteriores não mudam.", "ok")
        elif acao == "adicionar":
            prox = db().execute("SELECT COALESCE(MAX(ordem),0) FROM checklist_itens WHERE COALESCE(modelo_id,1)=?",
                                (mid,)).fetchone()[0]
            n = 0
            for linha in request.form.get("texto", "").splitlines():
                linha = linha.strip()
                if not linha:
                    continue
                if ";" in linha:
                    grupo, desc = [x.strip() for x in linha.split(";", 1)]
                else:
                    grupo, desc = request.form.get("grupo", "").strip(), linha
                if desc:
                    prox += 10
                    n += 1
                    db().execute("INSERT INTO checklist_itens(ordem, grupo, descricao, desde, modelo_id) "
                                 "VALUES(?,?,?,?,?)", (prox, grupo, desc, comp, mid))
            if n:
                log("Adicionou itens ao modelo do checklist", competencia=comp,
                    detalhe=f"{nome_m}: {n} item(ns){a_partir}")
            flash(f"{n} item(ns) adicionado(s){a_partir}.", "ok" if n else "erro")
        db().commit()
        return redirect(url_for("admin_checklist", modelo=mid))
    uso = {r[0]: r[1] for r in db().execute(
        f"SELECT {modelo_sql('e.id', ':c')} AS m, COUNT(*) FROM empresas e WHERE e.ativa=1 GROUP BY m", {"c": comp})}
    return render_template("admin_checklist.html", itens=itens_modelo(comp, mid), modelos=list(modelos.values()),
                           modelo=modelos[mid], uso=uso, obrigacoes=obrigacoes_lista())


# --------------------------------------------------------------------------
# Backup em Excel (.xlsx): uma planilha por empresa
# --------------------------------------------------------------------------
def nome_planilha(texto, usados):
    base = re.sub(r"[\[\]:*?/\\]", " ", texto or "Empresa").strip()[:28] or "Empresa"
    nome, n = base, 2
    while nome.lower() in usados:
        nome = f"{base[:26]} {n}"
        n += 1
    usados.add(nome.lower())
    return nome


def gera_backup_xlsx(comp, ids):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    negrito, titulo = Font(bold=True), Font(bold=True, size=13, color="1F4E79")
    cab = PatternFill("solid", fgColor="DCE6F1")
    wb = Workbook()
    resumo = wb.active
    resumo.title = "Resumo"
    resumo.append([f"AsseCheck {VERSION} · backup da competência {fmt_comp(comp)}"])
    resumo["A1"].font = titulo
    resumo.append([f"Gerado em {datetime.now().strftime('%d/%m/%Y %H:%M')} por {g.user['nome']}"])
    resumo.append([])
    cols = ["Código", "Empresa", "CNPJ", "Regime", "Cidade", "UF", "Responsáveis", "Status", "Checklist", "Início",
            "Fim", "Finalizado por", "Tempo", "E-mail enviado", "WhatsApp", "Obs."]
    resumo.append(cols)
    for c in resumo[4]:
        c.font, c.fill = negrito, cab
    usados = {"resumo"}
    tarefas = consulta_tarefas(comp, ids=ids)
    for tf in tarefas:
        emp = db().execute("SELECT * FROM empresas WHERE id=?", (tf["empresa_id"],)).fetchone()
        t = db().execute("SELECT * FROM tarefas WHERE id=?", (tf["tarefa_id"],)).fetchone()
        ctrl = controle_da_tarefa(t)
        enviado = db().execute("SELECT MAX(enviado_em) FROM emails WHERE tarefa_id=? AND status='enviado'",
                               (t["id"],)).fetchone()[0]
        resumo.append([tf["codigo"], tf["nome"], tf["cnpj"], tf["regime"], emp["cidade"], emp["uf"],
                       tf["responsaveis"], STATUS_TAREFA[tf["status"]], f"{tf['feitos']}/{tf['n_itens']}",
                       f_dt(tf["iniciado_em"]), f_dt(tf["finalizado_em"]), tf["finalizado_por_nome"], f_dur(tf),
                       f_dt(enviado) if enviado else ("sem e-mail" if emp["sem_email"] else "não"),
                       "sim" if ctrl["whats"] else "", ctrl["obs"] or ""])
        ws = wb.create_sheet(nome_planilha(f"{tf['codigo'] + ' ' if tf['codigo'] else ''}{tf['nome']}", usados))
        ws.append([tf["nome"]])
        ws["A1"].font = titulo
        info = [("Código", tf["codigo"]), ("CNPJ", tf["cnpj"]), ("Regime", tf["regime"]),
                ("Cidade/UF", " / ".join(x for x in (emp["cidade"], emp["uf"]) if x)),
                ("E-mail", emp["email"]), ("Competência", fmt_comp(comp)), ("Status", STATUS_TAREFA[tf["status"]]),
                ("Início", f"{f_dt(tf['iniciado_em'])} {tf['iniciado_por_nome'] or ''}".strip()),
                ("Fim", f"{f_dt(tf['finalizado_em'])} {tf['finalizado_por_nome'] or ''}".strip()),
                ("Tempo", f_dur(tf)), ("Responsáveis", tf["responsaveis"]),
                ("Impostos", ", ".join(obrigacoes_da_empresa(emp["id"]))),
                ("E-mail enviado", f_dt(enviado) if enviado else ("sem e-mail" if emp["sem_email"] else "não")),
                ("WhatsApp avisado", "sim" if ctrl["whats"] else "não"), ("Obs.", ctrl["obs"] or "")]
        for k, v in info:
            ws.append([k, v or ""])
            ws.cell(ws.max_row, 1).font = negrito
        ws.append([])
        ws.append(["Checklist"])
        ws.cell(ws.max_row, 1).font = titulo
        ws.append(["Grupo", "Item", "Situação", "Observação", "Marcado por", "Em"])
        for c in ws[ws.max_row]:
            c.font, c.fill = negrito, cab
        marcados = {r["item_id"]: r for r in db().execute(
            "SELECT ti.*, u.nome AS usuario FROM tarefa_itens ti LEFT JOIN usuarios u ON u.id=ti.usuario_id "
            "WHERE tarefa_id=?", (t["id"],))}
        for it in itens_empresa(emp["id"], comp):
            m = marcados.get(it["id"])
            ws.append([it["grupo"] or "", it["descricao"], STATUS_ITEM[m["status"] if m else "pendente"],
                       (m["obs"] if m else "") or "", (m["usuario"] if m else "") or "",
                       f_dt(m["atualizado_em"]) if m else ""])
        fat = db().execute("SELECT * FROM faturamento WHERE tarefa_id=? ORDER BY anexo", (t["id"],)).fetchall()
        if fat or anexos_de(emp):
            ws.append([])
            ws.append(["Simples Nacional"])
            ws.cell(ws.max_row, 1).font = titulo
            ws.append(["Anexo", "Receita mercado interno", "Receita exportação"])
            for c in ws[ws.max_row]:
                c.font, c.fill = negrito, cab
            for r in fat:
                ws.append([simples.ANEXOS.get(r["anexo"], r["anexo"]), r["receita_interna"], r["receita_exportacao"]])
            if anexos_de(emp):
                p = painel_simples(emp, t, com_notas=False)
                if p["exportacao"]:
                    ws.append(["RBT12 mercado interno", p["rbt12"], f"({p['modo']})"])
                    ws.append(["RBT12 exportação", p["rbt12_ext"], f"({p['modo']})"])
                    for c in p["calc"]:
                        ws.append([f"Anexo {c['anexo']}: alíquota interno / exportação",
                                   f"{c['faixa'] or '>6'}ª faixa · {f_pct(c['aliquota_efetiva'])}",
                                   f"{c['faixa_exportacao'] or '>6'}ª faixa · {f_pct(c['aliquota_exportacao'])}"])
                else:
                    ws.append(["RBT12", p["rbt12"], f"({p['modo']})"])
                    for c in p["calc"]:
                        ws.append([f"Anexo {c['anexo']}: alíquota efetiva",
                                   f"{c['faixa'] or '>6'}ª faixa · {f_pct(c['aliquota_efetiva'])}"])
                ws.append(["DAS estimado", p["total"]])
                for a in p["avisos"]:
                    ws.append(["Aviso", a])
        emails_t = db().execute("SELECT * FROM emails WHERE tarefa_id=? ORDER BY id", (t["id"],)).fetchall()
        if emails_t:
            ws.append([])
            ws.append(["E-mails"])
            ws.cell(ws.max_row, 1).font = titulo
            ws.append(["Assunto", "Para", "Status", "Enviado em", "Anexos"])
            for c in ws[ws.max_row]:
                c.font, c.fill = negrito, cab
            for m in emails_t:
                ws.append([m["assunto_enviado"] or m["assunto"], m["para"], m["status"], f_dt(m["enviado_em"]),
                           ", ".join(a["nome"] for a in json.loads(m["anexos"] or "[]"))])
        if pode("ver_logs"):
            hist = db().execute("SELECT l.*, u.nome AS usuario FROM logs l LEFT JOIN usuarios u ON u.id=l.usuario_id "
                                "WHERE l.empresa_id=? AND l.competencia=? ORDER BY l.id", (emp["id"], comp)).fetchall()
            if hist:
                ws.append([])
                ws.append(["Histórico"])
                ws.cell(ws.max_row, 1).font = titulo
                for h in hist:
                    ws.append([f_dt(h["criado_em"]), h["usuario"] or "", h["acao"], h["detalhe"] or ""])
        for i, larg in enumerate([22, 48, 16, 30, 18, 17], start=1):
            ws.column_dimensions[get_column_letter(i)].width = larg
        for row in ws.iter_rows():
            for c in row:
                c.alignment = Alignment(vertical="top", wrap_text=c.column == 2)
    for i, larg in enumerate([10, 36, 20, 18, 16, 5, 22, 14, 10, 17, 17, 16, 12, 16, 10, 40], start=1):
        resumo.column_dimensions[get_column_letter(i)].width = larg
    resumo.freeze_panes = "A5"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), len(tarefas)


@app.route("/backup", methods=["GET", "POST"])
@login_required
def backup():
    """Backup em .xlsx de qualquer competência: o administrador (ou quem vê todas) baixa todas as empresas;
    cada usuário baixa só as suas."""
    todas = pode("ver_todas")
    if request.method == "POST":
        comp = le_comp(request.form.get("competencia", ""))
        if not comp:
            flash("Competência inválida: use MM/AAAA, por exemplo 11/2026.", "erro")
            return redirect(url_for("backup"))
        ensure_tarefas(comp)
        ids = None if todas else [r[0] for r in db().execute(
            "SELECT e.id FROM empresas e WHERE " + sql_minhas("e.id", ":c", g.user["id"]), {"c": comp})]
        if ids is not None and not ids:
            flash("Você não tem empresas atribuídas.", "erro")
            return redirect(url_for("backup"))
        dados, n = gera_backup_xlsx(comp, ids)
        log("Baixou backup .xlsx", competencia=comp, detalhe=f"{n} empresa(s)" + ("" if todas else " (as suas)"))
        db().commit()
        nome = f"AsseCheck_{comp[5:7]}-{comp[:4]}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return Response(dados, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename={nome}"})
    return render_template("backup.html", todas=todas)


@app.errorhandler(403)
def e403(e):
    return render_template("erro.html", msg="Você não tem acesso a esta página ou empresa."), 403


@app.errorhandler(404)
def e404(e):
    return render_template("erro.html", msg="Página não encontrada."), 404


@app.errorhandler(400)
def e400(e):
    return render_template("erro.html", msg=getattr(e, "description", "Requisição inválida.")), 400


# --------------------------------------------------------------------------
# Inicialização
# --------------------------------------------------------------------------
def ler_config():
    cfg = {"porta": 8080, "abrir_navegador": True}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as fh:
                cfg.update(json.load(fh))
        except Exception as ex:  # noqa: BLE001
            print(f"Aviso: não consegui ler config.json ({ex}); usando padrões.")
    else:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2)
    return cfg


def ips_locais():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips)


def porta_em_uso(porta):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", porta)) == 0


BACKUP_DIAS = 30
_ultimo_backup = {"dia": None}


def backup_diario():
    """Uma cópia do banco por dia em backups_automaticos (guarda os últimos 30 dias). Não apaga nada do banco."""
    hoje = date.today().isoformat()
    if _ultimo_backup["dia"] == hoje:
        return
    if not os.path.exists(DB_PATH):
        return
    pasta = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "backups_automaticos")
    destino = os.path.join(pasta, f"assecheck_{hoje}.db")
    try:
        os.makedirs(pasta, exist_ok=True)
        if not os.path.exists(destino):
            tmp = destino + ".tmp"
            src = sqlite3.connect(DB_PATH)
            dst = sqlite3.connect(tmp)
            src.backup(dst)
            dst.close()
            src.close()
            os.replace(tmp, destino)
        antigos = sorted(f for f in os.listdir(pasta) if f.startswith("assecheck_") and f.endswith(".db"))
        for f in antigos[:-BACKUP_DIAS]:
            os.remove(os.path.join(pasta, f))
        _ultimo_backup["dia"] = hoje
    except Exception as ex:  # noqa: BLE001 - backup nunca derruba o sistema
        print(f"Aviso: backup automático falhou: {ex}")


def backup_antes(rotulo):
    """Cópia do banco antes de uma ação que apaga dados (v1.16). Devolve o caminho ou levanta erro."""
    pasta = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "backups_automaticos")
    os.makedirs(pasta, exist_ok=True)
    destino = os.path.join(pasta, f"antes_{rotulo}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db")
    db().commit()
    dst = sqlite3.connect(destino)
    db().backup(dst)
    dst.close()
    return destino


def apagar_empresas(ids):
    """Apaga de vez as empresas e tudo que é delas (competências, checklist próprio, e-mails, observações).
    Os logs ficam (com o nome da empresa no detalhe). Faz backup do banco antes."""
    rows = db().execute(f"SELECT id, codigo, nome, cnpj FROM empresas WHERE id IN ({','.join('?' * len(ids))})",
                        ids).fetchall() if ids else []
    if not rows:
        return 0, None
    arq = backup_antes("apagar_empresas")
    for e in rows:
        eid = e["id"]
        db().execute("DELETE FROM emails WHERE empresa_id=?", (eid,))
        db().execute("DELETE FROM tarefas WHERE empresa_id=?", (eid,))
        db().execute("DELETE FROM empresa_item_oculto WHERE empresa_id=?", (eid,))
        db().execute("DELETE FROM tarefa_itens WHERE item_id IN (SELECT id FROM checklist_itens WHERE empresa_id=?)",
                     (eid,))
        db().execute("DELETE FROM empresa_item_oculto WHERE item_id IN (SELECT id FROM checklist_itens "
                     "WHERE empresa_id=?)", (eid,))
        db().execute("UPDATE checklist_itens SET origem_id=NULL WHERE origem_id IN (SELECT id FROM checklist_itens "
                     "WHERE empresa_id=?)", (eid,))
        db().execute("DELETE FROM checklist_itens WHERE empresa_id=?", (eid,))
        db().execute("DELETE FROM empresas WHERE id=?", (eid,))
        log("Apagou empresa", None, detalhe=f"{(e['codigo'] + ' · ') if e['codigo'] else ''}{e['nome']}"
            f"{(' · CNPJ ' + e['cnpj']) if e['cnpj'] else ''} (id {eid}); backup: {os.path.basename(arq)}")
    return len(rows), arq


@app.before_request
def backup_do_dia():
    if _ultimo_backup["dia"] != date.today().isoformat():
        backup_diario()


def main():
    from waitress import serve
    cfg = ler_config()
    porta = int(cfg.get("porta", 8080))
    backup_diario()  # cópia do dia antes de qualquer atualização do banco
    init_db()
    print("=" * 64)
    print(f"  AsseCheck {VERSION} - Fiscalizador com checklist")
    print("=" * 64)
    if porta_em_uso(porta):
        print(f"\nA porta {porta} já está em uso: o AsseCheck provavelmente já está aberto.")
        print(f"Acesse http://localhost:{porta} no navegador.")
        if cfg.get("abrir_navegador", True):
            webbrowser.open(f"http://localhost:{porta}")
        input("\nPressione Enter para fechar esta janela...")
        return
    print(f"\n  Banco de dados: {DB_PATH}")
    print("\n  Acesse pelo navegador:")
    print(f"    Neste computador:  http://localhost:{porta}")
    for ip in ips_locais():
        print(f"    Outros PCs da rede: http://{ip}:{porta}")
    print("\n  Mantenha esta janela aberta enquanto o sistema estiver em uso.")
    print("  Para encerrar o servidor, feche esta janela.\n")
    if cfg.get("abrir_navegador", True):
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{porta}")).start()
    serve(app, host=cfg.get("host", "0.0.0.0"), port=porta, threads=16, ident="AsseCheck")


if __name__ == "__main__":
    main()
