"""AsseCheck - Fiscalizador com checklist (Assebel Contabilidade).

Servidor local (Flask + Waitress + SQLite) acessado pelo navegador
a partir de qualquer PC da rede do escritório.
"""
import csv
import io
import json
import os
import secrets
import socket
import sqlite3
import sys
import threading
import webbrowser
from datetime import datetime, date
from functools import wraps

from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

VERSION = "1.2.0"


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
  empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES checklist_itens(id),
  usuario_id INTEGER, criado_em TEXT,
  PRIMARY KEY(empresa_id, item_id));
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
    if con.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 0:
        con.execute(
            "INSERT INTO usuarios(nome, login, senha_hash, perfil, trocar_senha, criado_em) VALUES(?,?,?,?,1,?)",
            ("Administrador", "admin", generate_password_hash("admin"), "supervisor", agora()))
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


@app.template_filter("dur")
def f_dur(t):
    return fmt_dur(duracao_seg(t["iniciado_em"], t["finalizado_em"]))


@app.context_processor
def inject():
    return {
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
    uid = session.get("uid")
    if uid:
        u = db().execute("SELECT * FROM usuarios WHERE id=? AND ativo=1", (uid,)).fetchone()
        if u:
            g.user = u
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


def supervisor_required(f):
    @wraps(f)
    @login_required
    def w(*a, **k):
        if g.user["perfil"] != "supervisor":
            abort(403)
        return f(*a, **k)
    return w


def is_sup():
    return g.user is not None and g.user["perfil"] == "supervisor"


def pode_acessar(empresa_id):
    if is_sup():
        return True
    return db().execute("SELECT 1 FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?",
                        (g.user["id"], empresa_id)).fetchone() is not None


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        lg = request.form.get("login", "").strip()
        pw = request.form.get("senha", "")
        u = db().execute("SELECT * FROM usuarios WHERE login=?", (lg,)).fetchone()
        if u and u["ativo"] and check_password_hash(u["senha_hash"], pw):
            token = session.get("_csrf")
            session.clear()
            session["_csrf"] = token or secrets.token_hex(16)
            session["uid"] = u["id"]
            session.permanent = True
            log("Login", usuario_id=u["id"])
            db().commit()
            nxt = request.args.get("next") or ""
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))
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
    c = request.form.get("competencia", "")
    try:
        datetime.strptime(c, "%Y-%m")
        session["competencia"] = c
    except ValueError:
        pass
    return redirect(request.form.get("voltar") or url_for("dashboard"))


# --------------------------------------------------------------------------
# Consultas de tarefas
# --------------------------------------------------------------------------
def aplica(e):
    """Condição SQL: item `ci` vale para a empresa `e` (modelo geral não removido + itens próprios)."""
    return (f"ci.ativo=1 AND (ci.empresa_id IS NULL OR ci.empresa_id={e}) AND NOT EXISTS "
            f"(SELECT 1 FROM empresa_item_oculto o WHERE o.empresa_id={e} AND o.item_id=ci.id)")


def itens_empresa(empresa_id):
    return db().execute(f"SELECT ci.* FROM checklist_itens ci WHERE {aplica('?')} ORDER BY ci.ordem, ci.id",
                        (empresa_id, empresa_id)).fetchall()


def itens_modelo():
    return db().execute("SELECT * FROM checklist_itens WHERE ativo=1 AND empresa_id IS NULL "
                        "ORDER BY ordem, id").fetchall()


def consulta_tarefas(comp, usuario_id=None, status=None, busca=None, ids=None):
    sql = f"""
    SELECT e.id AS empresa_id, e.codigo, e.nome, e.cnpj, e.regime,
           t.id AS tarefa_id, t.status, t.iniciado_em, t.finalizado_em,
           ui.nome AS iniciado_por_nome, uf.nome AS finalizado_por_nome,
           (SELECT COUNT(*) FROM tarefa_itens ti JOIN checklist_itens ci ON ci.id=ti.item_id
              WHERE ti.tarefa_id=t.id AND ti.status IN ('ok','na') AND {aplica('e.id')}) AS feitos,
           (SELECT COUNT(*) FROM checklist_itens ci WHERE {aplica('e.id')}) AS n_itens,
           (SELECT GROUP_CONCAT(u.nome, ', ') FROM usuario_empresa ue JOIN usuarios u ON u.id=ue.usuario_id
              WHERE ue.empresa_id=e.id AND u.ativo=1) AS responsaveis
    FROM empresas e
    JOIN tarefas t ON t.empresa_id=e.id AND t.competencia=?
    LEFT JOIN usuarios ui ON ui.id=t.iniciado_por
    LEFT JOIN usuarios uf ON uf.id=t.finalizado_por
    WHERE e.ativa=1"""
    args = [comp]
    if usuario_id:
        sql += " AND e.id IN (SELECT empresa_id FROM usuario_empresa WHERE usuario_id=?)"
        args.append(usuario_id)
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
    tempos = [duracao_seg(t["iniciado_em"], t["finalizado_em"]) for t in tarefas
              if t["status"] == "concluida" and t["iniciado_em"]]
    return {
        "total": total, "concluidas": concl, "andamento": andam, "nao_iniciadas": nao, "pendentes": pend,
        "pct_pendentes": round(pend * 100 / total, 1) if total else 0,
        "pct_concluidas": round(concl * 100 / total, 1) if total else 0,
        "tempo_medio": fmt_dur(sum(tempos) // len(tempos)) if tempos else "",
    }


# --------------------------------------------------------------------------
# Telas principais
# --------------------------------------------------------------------------
@app.route("/")
@login_required
def dashboard():
    comp = comp_atual()
    ensure_tarefas(comp)
    minhas = consulta_tarefas(comp, usuario_id=g.user["id"])
    ctx = {"r": resumo(minhas), "proximas": [t for t in minhas if t["status"] != "concluida"][:12]}
    if is_sup():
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
        ctx["ultimos_logs"] = db().execute(
            "SELECT l.*, u.nome AS usuario, e.nome AS empresa FROM logs l "
            "LEFT JOIN usuarios u ON u.id=l.usuario_id LEFT JOIN empresas e ON e.id=l.empresa_id "
            "ORDER BY l.id DESC LIMIT 15").fetchall()
    return render_template("dashboard.html", **ctx)


@app.route("/empresas")
@login_required
def empresas():
    comp = comp_atual()
    ensure_tarefas(comp)
    status = request.args.get("status", "")
    busca = request.args.get("q", "").strip()
    uid = g.user["id"]
    filtro_usuario = None
    if is_sup():
        fu = request.args.get("usuario", "")
        filtro_usuario = int(fu) if fu.isdigit() else None
        uid = filtro_usuario
    tarefas = consulta_tarefas(comp, usuario_id=uid, status=status, busca=busca)
    if request.args.get("csv"):
        return csv_response(
            f"empresas_{comp}.csv",
            ["Código", "Empresa", "CNPJ", "Regime", "Responsáveis", "Status", "Itens feitos", "Início",
             "Iniciado por", "Fim", "Finalizado por", "Tempo"],
            [[t["codigo"], t["nome"], t["cnpj"], t["regime"], t["responsaveis"], STATUS_TAREFA[t["status"]],
              f"{t['feitos']}/{t['n_itens']}", f_dt(t["iniciado_em"]), t["iniciado_por_nome"],
              f_dt(t["finalizado_em"]), t["finalizado_por_nome"], f_dur(t)] for t in tarefas])
    usuarios = db().execute("SELECT * FROM usuarios WHERE ativo=1 ORDER BY nome").fetchall() if is_sup() else []
    return render_template("empresas.html", tarefas=tarefas, status=status, busca=busca, usuarios=usuarios,
                           filtro_usuario=filtro_usuario, itens=itens_modelo(), r=resumo(tarefas))


def get_tarefa(empresa_id, comp):
    ensure_tarefas(comp)
    t = db().execute("SELECT * FROM tarefas WHERE empresa_id=? AND competencia=?", (empresa_id, comp)).fetchone()
    if t is None:  # empresa inativa
        db().execute("INSERT OR IGNORE INTO tarefas(empresa_id, competencia) VALUES(?,?)", (empresa_id, comp))
        t = db().execute("SELECT * FROM tarefas WHERE empresa_id=? AND competencia=?", (empresa_id, comp)).fetchone()
    return t


def iniciar(t):
    if t["status"] == "pendente":
        db().execute("UPDATE tarefas SET status='andamento', iniciado_em=?, iniciado_por=? WHERE id=?",
                     (agora(), g.user["id"], t["id"]))
        log("Iniciou empresa", t["empresa_id"], t["competencia"])
        return True
    return False


def itens_pendentes(t):
    return db().execute(
        "SELECT COUNT(*) FROM checklist_itens ci LEFT JOIN tarefa_itens ti ON ti.item_id=ci.id AND ti.tarefa_id=? "
        f"WHERE {aplica('?')} AND COALESCE(ti.status,'pendente')='pendente'",
        (t["id"], t["empresa_id"], t["empresa_id"])).fetchone()[0]


def finalizar(t):
    if t["status"] == "concluida":
        return "ja"
    if itens_pendentes(t):
        return "pendente"
    inicio = t["iniciado_em"] or agora()
    db().execute("UPDATE tarefas SET status='concluida', iniciado_em=?, iniciado_por=COALESCE(iniciado_por, ?), "
                 "finalizado_em=?, finalizado_por=? WHERE id=?",
                 (inicio, g.user["id"], agora(), g.user["id"], t["id"]))
    log("Finalizou empresa", t["empresa_id"], t["competencia"],
        f"Tempo: {fmt_dur(duracao_seg(inicio, agora()))}")
    return "ok"


def reabrir(t, motivo=""):
    if t["status"] != "concluida":
        return False
    db().execute("UPDATE tarefas SET status='andamento', finalizado_em=NULL, finalizado_por=NULL WHERE id=?",
                 (t["id"],))
    log("Reabriu empresa", t["empresa_id"], t["competencia"], motivo or None)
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
    itens = itens_empresa(empresa_id)

    if request.method == "POST":
        acao = request.form.get("acao", "finalizar")
        if acao == "iniciar":
            iniciar(t)
        elif acao == "reabrir":
            reabrir(t, request.form.get("motivo", "").strip())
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
            elif alterados:
                flash("Checklist salvo.", "ok")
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
        "SELECT ci.*, u.nome AS usuario, o.criado_em AS removido_em FROM empresa_item_oculto o "
        "JOIN checklist_itens ci ON ci.id=o.item_id LEFT JOIN usuarios u ON u.id=o.usuario_id "
        "WHERE o.empresa_id=? AND ci.ativo=1 ORDER BY ci.ordem", (empresa_id,)).fetchall()
    grupos = [r[0] for r in db().execute(
        "SELECT DISTINCT grupo FROM checklist_itens WHERE ativo=1 AND grupo<>'' ORDER BY grupo").fetchall()]
    return render_template("tarefa.html", emp=emp, t=t, tf=t_full[0] if t_full else None, itens=itens,
                           marcados=marcados, hist=hist, removidos=removidos, grupos=grupos)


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
    it = db().execute(f"SELECT ci.* FROM checklist_itens ci WHERE ci.id=? AND {aplica('?')}",
                      (iid if iid.isdigit() else 0, empresa_id, empresa_id)).fetchone()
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


@app.route("/empresa/<int:empresa_id>/itens", methods=["POST"])
@login_required
def editar_itens(empresa_id):
    """Usuário ou supervisor adiciona/remove itens do checklist desta empresa."""
    emp = db().execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if emp is None:
        abort(404)
    if not pode_acessar(empresa_id):
        abort(403)
    comp = comp_atual()
    acao = request.values.get("acao")
    iid = request.values.get("item_id", "")
    iid = int(iid) if iid.isdigit() else 0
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
            db().execute("INSERT INTO checklist_itens(ordem, grupo, descricao, empresa_id) VALUES(?,?,?,?)",
                         (ordem + 1, grupo, desc, empresa_id))
            log("Adicionou item ao checklist da empresa", empresa_id, comp, f"{grupo}: {desc}")
            flash("Item adicionado ao checklist desta empresa.", "ok")
    elif acao == "remover":
        it = db().execute("SELECT * FROM checklist_itens WHERE id=? AND ativo=1", (iid,)).fetchone()
        if it is None or (it["empresa_id"] and it["empresa_id"] != empresa_id):
            abort(404)
        if it["empresa_id"]:
            db().execute("UPDATE checklist_itens SET ativo=0 WHERE id=?", (iid,))
        else:
            db().execute("INSERT OR IGNORE INTO empresa_item_oculto(empresa_id, item_id, usuario_id, criado_em) "
                         "VALUES(?,?,?,?)", (empresa_id, iid, g.user["id"], agora()))
        log("Removeu item do checklist da empresa", empresa_id, comp, it["descricao"])
        flash(f"Item removido do checklist desta empresa: {it['descricao']}", "ok")
    elif acao == "restaurar":
        it = db().execute("SELECT * FROM checklist_itens WHERE id=?", (iid,)).fetchone()
        if it and db().execute("DELETE FROM empresa_item_oculto WHERE empresa_id=? AND item_id=?",
                               (empresa_id, iid)).rowcount:
            log("Restaurou item do checklist da empresa", empresa_id, comp, it["descricao"])
            flash(f"Item restaurado: {it['descricao']}", "ok")
    db().commit()
    return redirect(url_for("tarefa", empresa_id=empresa_id))


@app.route("/lote", methods=["POST"])
@login_required
def lote():
    comp = comp_atual()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    acao = request.form.get("acao_lote", "")
    voltar = request.form.get("voltar") or url_for("empresas")
    if not ids:
        flash("Selecione ao menos uma empresa.", "erro")
        return redirect(voltar)
    ids = [i for i in ids if pode_acessar(i)]
    tarefas = [get_tarefa(i, comp) for i in ids]
    feitos, ignorados = 0, 0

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
            itens = [it for it in itens_empresa(t["empresa_id"]) if item_id == "todos" or str(it["id"]) == item_id]
            if not itens:  # item removido do checklist desta empresa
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
                feitos += 1
            elif res == "pendente":
                ignorados += 1
    elif acao == "reabrir":
        for t in tarefas:
            feitos += reabrir(t, "Reabertura em lote")
    elif acao in ("atribuir", "desatribuir") and is_sup():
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
        flash("Escolha a ação em lote.", "erro")
        return redirect(voltar)
    db().commit()
    msg = f"Ação em lote aplicada em {feitos} empresa(s)."
    if ignorados:
        msg += f" {ignorados} não alterada(s) (já concluídas, com itens pendentes ou sem esse item no checklist)."
    flash(msg, "ok" if feitos else "erro")
    return redirect(voltar)


# --------------------------------------------------------------------------
# Supervisor: logs
# --------------------------------------------------------------------------
@app.route("/logs")
@supervisor_required
def logs():
    f = {k: request.args.get(k, "").strip() for k in ("usuario", "empresa", "acao", "de", "ate", "competencia")}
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
    sql += " ORDER BY l.id DESC"
    if request.args.get("csv"):
        rows = db().execute(sql, args).fetchall()
        return csv_response("logs.csv", ["Data/hora", "Usuário", "Ação", "Código", "Empresa", "Competência",
                                         "Detalhe", "IP"],
                            [[f_dt(r["criado_em"]), r["usuario"], r["acao"], r["codigo"], r["empresa"],
                              fmt_comp(r["competencia"]), r["detalhe"], r["ip"]] for r in rows])
    rows = db().execute(sql + " LIMIT 1000", args).fetchall()
    usuarios = db().execute("SELECT * FROM usuarios ORDER BY nome").fetchall()
    acoes = [r[0] for r in db().execute("SELECT DISTINCT acao FROM logs ORDER BY acao").fetchall()]
    return render_template("logs.html", rows=rows, f=f, usuarios=usuarios, acoes=acoes)


def csv_response(nome, cab, linhas):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(cab)
    for l in linhas:
        w.writerow(["" if v is None else v for v in l])
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={nome}"})


# --------------------------------------------------------------------------
# Supervisor: cadastros
# --------------------------------------------------------------------------
@app.route("/admin/usuarios", methods=["GET", "POST"])
@supervisor_required
def admin_usuarios():
    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        lg = request.form.get("login", "").strip()
        senha = request.form.get("senha", "")
        perfil = "supervisor" if request.form.get("perfil") == "supervisor" else "usuario"
        if not nome or not lg or len(senha) < 4:
            flash("Preencha nome, login e uma senha inicial de pelo menos 4 caracteres.", "erro")
        elif db().execute("SELECT 1 FROM usuarios WHERE login=?", (lg,)).fetchone():
            flash("Já existe um usuário com esse login.", "erro")
        else:
            db().execute("INSERT INTO usuarios(nome, login, senha_hash, perfil, trocar_senha, criado_em) "
                         "VALUES(?,?,?,?,1,?)", (nome, lg, generate_password_hash(senha), perfil, agora()))
            log("Criou usuário", detalhe=f"{nome} ({lg}) - {perfil}")
            db().commit()
            flash(f"Usuário {nome} criado. Ele deverá trocar a senha no primeiro acesso.", "ok")
        return redirect(url_for("admin_usuarios"))
    rows = db().execute(
        "SELECT u.*, (SELECT COUNT(*) FROM usuario_empresa ue JOIN empresas e ON e.id=ue.empresa_id AND e.ativa=1 "
        "WHERE ue.usuario_id=u.id) AS n_empresas FROM usuarios u ORDER BY u.ativo DESC, u.nome").fetchall()
    return render_template("admin_usuarios.html", rows=rows)


@app.route("/admin/usuarios/<int:uid>", methods=["GET", "POST"])
@supervisor_required
def admin_usuario(uid):
    u = db().execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone()
    if u is None:
        abort(404)
    if request.method == "POST":
        nome = request.form.get("nome", "").strip() or u["nome"]
        perfil = "supervisor" if request.form.get("perfil") == "supervisor" else "usuario"
        ativo = 1 if request.form.get("ativo") else 0
        if uid == g.user["id"] and (perfil != "supervisor" or not ativo):
            flash("Você não pode remover seu próprio perfil de supervisor nem se desativar.", "erro")
            return redirect(url_for("admin_usuario", uid=uid))
        db().execute("UPDATE usuarios SET nome=?, perfil=?, ativo=? WHERE id=?", (nome, perfil, ativo, uid))
        senha = request.form.get("senha", "")
        if senha:
            if len(senha) < 4:
                flash("Senha muito curta (mínimo 4).", "erro")
                return redirect(url_for("admin_usuario", uid=uid))
            db().execute("UPDATE usuarios SET senha_hash=?, trocar_senha=1 WHERE id=?",
                         (generate_password_hash(senha), uid))
        novas = {int(i) for i in request.form.getlist("empresas") if i.isdigit()}
        antigas = {r[0] for r in db().execute("SELECT empresa_id FROM usuario_empresa WHERE usuario_id=?",
                                              (uid,)).fetchall()}
        for e in novas - antigas:
            db().execute("INSERT INTO usuario_empresa(usuario_id, empresa_id) VALUES(?,?)", (uid, e))
        for e in antigas - novas:
            db().execute("DELETE FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?", (uid, e))
        log("Alterou usuário", detalhe=f"{nome}: perfil={perfil}, ativo={'sim' if ativo else 'não'}, "
            f"+{len(novas - antigas)} / -{len(antigas - novas)} empresas" + (", senha redefinida" if senha else ""))
        db().commit()
        flash("Usuário salvo.", "ok")
        return redirect(url_for("admin_usuario", uid=uid))
    emps = db().execute(
        "SELECT e.*, EXISTS(SELECT 1 FROM usuario_empresa WHERE usuario_id=? AND empresa_id=e.id) AS marcada "
        "FROM empresas e WHERE e.ativa=1 ORDER BY CAST(e.codigo AS INTEGER), e.codigo, e.nome", (uid,)).fetchall()
    return render_template("admin_usuario.html", u=u, emps=emps)


@app.route("/admin/empresas", methods=["GET", "POST"])
@supervisor_required
def admin_empresas():
    if request.method == "POST":
        acao = request.form.get("acao")
        if acao == "nova":
            nome = request.form.get("nome", "").strip()
            if not nome:
                flash("Informe o nome da empresa.", "erro")
            else:
                cur = db().execute("INSERT INTO empresas(codigo, nome, cnpj, regime, criado_em) VALUES(?,?,?,?,?)",
                                   (request.form.get("codigo", "").strip(), nome,
                                    request.form.get("cnpj", "").strip(), request.form.get("regime", "").strip(),
                                    agora()))
                for uid in request.form.getlist("responsaveis"):
                    if uid.isdigit():
                        db().execute("INSERT OR IGNORE INTO usuario_empresa VALUES(?,?)", (int(uid), cur.lastrowid))
                log("Criou empresa", cur.lastrowid, detalhe=nome)
                flash(f"Empresa {nome} criada.", "ok")
        elif acao == "importar":
            n, erros = importar_empresas(request.form.get("texto", ""))
            flash(f"{n} empresa(s) importada(s)/atualizada(s)." + (f" Linhas ignoradas: {erros}" if erros else ""),
                  "ok" if n else "erro")
        elif acao == "lote":
            ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
            op = request.form.get("op")
            uid = request.form.get("usuario_id", "")
            n = 0
            for i in ids:
                if op == "ativar":
                    n += db().execute("UPDATE empresas SET ativa=1 WHERE id=? AND ativa=0", (i,)).rowcount
                elif op == "inativar":
                    n += db().execute("UPDATE empresas SET ativa=0 WHERE id=? AND ativa=1", (i,)).rowcount
                elif op == "atribuir" and uid.isdigit():
                    n += db().execute("INSERT OR IGNORE INTO usuario_empresa VALUES(?,?)", (int(uid), i)).rowcount
                elif op == "desatribuir" and uid.isdigit():
                    n += db().execute("DELETE FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?",
                                      (int(uid), i)).rowcount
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
    if q:
        sql += " AND (e.nome LIKE ? OR e.codigo LIKE ? OR e.cnpj LIKE ?)"
        args += [f"%{q}%"] * 3
    sql += " ORDER BY CAST(e.codigo AS INTEGER), e.codigo, e.nome"
    rows = db().execute(sql, args).fetchall()
    usuarios = db().execute("SELECT * FROM usuarios WHERE ativo=1 ORDER BY nome").fetchall()
    return render_template("admin_empresas.html", rows=rows, usuarios=usuarios, q=q, mostrar=mostrar)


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
        p += [""] * (5 - len(p))
        codigo, nome, cnpj, regime, logins = p[:5]
        if not nome:
            erros.append(str(num))
            continue
        ex = None
        if codigo:
            ex = db().execute("SELECT id FROM empresas WHERE codigo=?", (codigo,)).fetchone()
        if ex:
            eid = ex["id"]
            db().execute("UPDATE empresas SET nome=?, cnpj=COALESCE(NULLIF(?,''),cnpj), "
                         "regime=COALESCE(NULLIF(?,''),regime) WHERE id=?", (nome, cnpj, regime, eid))
        else:
            eid = db().execute("INSERT INTO empresas(codigo, nome, cnpj, regime, criado_em) VALUES(?,?,?,?,?)",
                               (codigo, nome, cnpj, regime, agora())).lastrowid
        for lg in [x.strip() for x in logins.replace("/", ",").replace("|", ",").split(",") if x.strip()]:
            u = db().execute("SELECT id FROM usuarios WHERE login=?", (lg,)).fetchone()
            if u:
                db().execute("INSERT OR IGNORE INTO usuario_empresa VALUES(?,?)", (u["id"], eid))
        n += 1
    if n:
        log("Importou empresas", detalhe=f"{n} linha(s)")
    return n, ", ".join(erros)


@app.route("/admin/empresas/<int:eid>", methods=["GET", "POST"])
@supervisor_required
def admin_empresa(eid):
    e = db().execute("SELECT * FROM empresas WHERE id=?", (eid,)).fetchone()
    if e is None:
        abort(404)
    if request.method == "POST":
        nome = request.form.get("nome", "").strip() or e["nome"]
        db().execute("UPDATE empresas SET codigo=?, nome=?, cnpj=?, regime=?, ativa=? WHERE id=?",
                     (request.form.get("codigo", "").strip(), nome, request.form.get("cnpj", "").strip(),
                      request.form.get("regime", "").strip(), 1 if request.form.get("ativa") else 0, eid))
        novos = {int(i) for i in request.form.getlist("responsaveis") if i.isdigit()}
        antigos = {r[0] for r in db().execute("SELECT usuario_id FROM usuario_empresa WHERE empresa_id=?",
                                              (eid,)).fetchall()}
        for u in novos - antigos:
            db().execute("INSERT INTO usuario_empresa VALUES(?,?)", (u, eid))
        for u in antigos - novos:
            db().execute("DELETE FROM usuario_empresa WHERE usuario_id=? AND empresa_id=?", (u, eid))
        log("Alterou empresa", eid, detalhe=nome)
        db().commit()
        flash("Empresa salva.", "ok")
        return redirect(url_for("admin_empresas"))
    usuarios = db().execute(
        "SELECT u.*, EXISTS(SELECT 1 FROM usuario_empresa WHERE empresa_id=? AND usuario_id=u.id) AS marcado "
        "FROM usuarios u WHERE u.ativo=1 ORDER BY u.nome", (eid,)).fetchall()
    return render_template("admin_empresa.html", e=e, usuarios=usuarios)


@app.route("/admin/checklist", methods=["GET", "POST"])
@supervisor_required
def admin_checklist():
    if request.method == "POST":
        acao = request.form.get("acao")
        if acao == "salvar":
            for it in db().execute("SELECT * FROM checklist_itens WHERE empresa_id IS NULL").fetchall():
                i = it["id"]
                if f"desc_{i}" not in request.form:
                    continue
                desc = request.form.get(f"desc_{i}", "").strip() or it["descricao"]
                ordem = request.form.get(f"ordem_{i}", "").strip()
                ordem = int(ordem) if ordem.lstrip("-").isdigit() else it["ordem"]
                grupo = request.form.get(f"grupo_{i}", "").strip()
                ativo = 1 if request.form.get(f"ativo_{i}") else 0
                db().execute("UPDATE checklist_itens SET descricao=?, ordem=?, grupo=?, ativo=? WHERE id=?",
                             (desc, ordem, grupo, ativo, i))
            log("Alterou checklist")
            flash("Checklist salvo.", "ok")
        elif acao == "adicionar":
            prox = db().execute("SELECT COALESCE(MAX(ordem),0) FROM checklist_itens").fetchone()[0]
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
                    db().execute("INSERT INTO checklist_itens(ordem, grupo, descricao) VALUES(?,?,?)",
                                 (prox, grupo, desc))
            if n:
                log("Adicionou itens ao checklist", detalhe=f"{n} item(ns)")
            flash(f"{n} item(ns) adicionado(s).", "ok" if n else "erro")
        db().commit()
        return redirect(url_for("admin_checklist"))
    itens = db().execute("SELECT * FROM checklist_itens WHERE empresa_id IS NULL "
                         "ORDER BY ativo DESC, ordem, id").fetchall()
    return render_template("admin_checklist.html", itens=itens)


@app.route("/admin/backup")
@supervisor_required
def admin_backup():
    tmp = os.path.join(DATA_DIR, f"_backup_tmp_{secrets.token_hex(4)}.db")
    try:
        dst = sqlite3.connect(tmp)
        db().backup(dst)
        dst.close()
        with open(tmp, "rb") as fh:
            data = fh.read()
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    log("Baixou backup")
    db().commit()
    nome = f"assecheck_backup_{datetime.now().strftime('%Y%m%d_%H%M')}.db"
    return Response(data, mimetype="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename={nome}"})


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


def main():
    from waitress import serve
    cfg = ler_config()
    porta = int(cfg.get("porta", 8080))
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
