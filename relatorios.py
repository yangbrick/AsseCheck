"""Leitura dos relatórios de notas da pasta de notas da empresa (v1.17).

Tipos reconhecidos (pelos exemplos do escritório):
  - Saídas NF-e (mod. 55) e NFC-e (mod. 65), layout RS: .txt separado por ";" com cabeçalho "dt_Emit;...".
  - Saídas NF-e e NFC-e, layout SC: .xlsx com a aba "Documentos" e A1 = "PeriodoDeReferencia".
  - NFS-e prestados de uma empresa (AutoConsulta): .xlsx com A1 "Relatório Prestados - ... - Competência MM/AAAA"
    ou .pdf com "Relatório de NFS-e - Prestados".
  - NFS-e retroativas de várias empresas: .xlsx com A1 "Relatório Retroativas - Competência MM/AAAA".

Regra: nunca adivinhar. Arquivo que não for de um desses formatos é ignorado e listado como "não reconhecido";
nota com situação desconhecida não é somada e gera aviso.
"""
import os
import re
from datetime import date, datetime

EXTENSOES = (".txt", ".csv", ".xlsx", ".pdf")
MAX_ARQUIVOS = 400
MAX_BYTES = 30 * 1024 * 1024


def digitos(s):
    return re.sub(r"\D", "", str(s or ""))


def valor(v):
    """'R$ 1.234,56', '1234,56', 1234.56 -> float (None se vazio/inválido)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("R$", "").replace("\xa0", " ").strip()
    if not s:
        return None
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-() ")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        x = float(s)
    except ValueError:
        return None
    return -x if neg else x


def comp_de_data(v):
    """date/datetime, 'dd/mm/aaaa' ou 'dd/mm/aa' -> 'AAAA-MM'."""
    if isinstance(v, (datetime, date)):
        return f"{v.year:04d}-{v.month:02d}"
    m = re.match(r"\s*(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b", str(v or ""))
    if not m:
        return None
    a = int(m.group(3))
    a = a + 2000 if a < 100 else a
    return f"{a:04d}-{int(m.group(2)):02d}"


def comp_de_mmaaaa(s):
    m = re.search(r"(\d{1,2})/(\d{4})", str(s or ""))
    return f"{int(m.group(2)):04d}-{int(m.group(1)):02d}" if m else None


def sim(v):
    return str(v or "").strip().lower() in ("sim", "s", "true", "1")


def _rel(arquivo, tipo, layout, cnpj=None, comp=None, nome=None):
    return {"arquivo": arquivo, "tipo": tipo, "layout": layout, "cnpj": digitos(cnpj) or None, "competencia": comp,
            "nome": nome, "total": 0.0, "exterior": 0.0, "notas": [], "avisos": []}


# --------------------------------------------------------------------------
# RS (.txt)
# --------------------------------------------------------------------------
def ler_txt_rs(caminho, texto):
    linhas = [ln for ln in texto.splitlines() if ln.strip()]
    if not linhas or not linhas[0].lower().startswith("dt_emit;"):
        return None
    cab = [c.strip().lower() for c in linhas[0].split(";")]

    def col(*nomes):
        for n in nomes:
            if n.lower() in cab:
                return cab.index(n.lower())
        return None
    ic = {"data": col("dt_Emit"), "cnpj": col("CNPJ_Emit"), "nome": col("Razao_Social_Emit"), "mod": col("Mod"),
          "serie": col("Serie"), "num": col("Numero"), "total": col("Total_NF-e"), "sit": col("Sit"),
          "es": col("E/S"), "chave": col("Chave_NF-e")}
    if None in (ic["data"], ic["cnpj"], ic["mod"], ic["total"]):
        return None
    grupos = {}
    for ln in linhas[1:]:
        p = ln.split(";")

        def g(k):
            i = ic[k]
            return p[i].strip() if i is not None and i < len(p) else ""
        if ic["es"] is not None and g("es").upper() not in ("S", ""):
            continue  # entradas não são faturamento
        mod = g("mod")
        tipo = "nfce" if mod == "65" else "saidas" if mod == "55" else None
        if tipo is None:
            continue
        comp = comp_de_data(g("data"))
        chave = (digitos(g("cnpj")), comp, tipo)
        r = grupos.get(chave)
        if r is None:
            r = grupos[chave] = _rel(caminho, tipo, "RS (.txt)", g("cnpj"), comp, g("nome"))
            r["_outras"] = {}
        sit = g("sit").upper()
        v = valor(g("total")) or 0.0
        nota = {"numero": g("num"), "serie": g("serie"), "chave": g("chave"), "valor": v, "situacao": sit}
        if sit == "N":
            r["notas"].append(nota)
            r["total"] += v
        else:
            r["_outras"].setdefault(sit or "(vazia)", []).append(nota)
    out = []
    for r in grupos.values():
        for sit, ns in r.pop("_outras").items():
            r["avisos"].append(f"{len(ns)} nota(s) com situação \"{sit}\" não somada(s) "
                               f"(só a situação N = normal é somada): R$ {sum(n['valor'] for n in ns):,.2f}")
        r["total"] = round(r["total"], 2)
        out.append(r)
    return out


# --------------------------------------------------------------------------
# Planilhas .xlsx
# --------------------------------------------------------------------------
def _linhas_xlsx(caminho):
    from openpyxl import load_workbook
    wb = load_workbook(caminho, read_only=True, data_only=True)
    try:
        abas = {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    finally:
        wb.close()
    return abas


def _cab(linha):
    return {str(c).strip().lower(): i for i, c in enumerate(linha or []) if c is not None and str(c).strip()}


def _vazia(linha):
    return all(c is None or str(c).strip() == "" for c in (linha or []))


def ler_xlsx_sc(caminho, linhas):
    cab = _cab(linhas[0])
    req = ("periododereferencia", "modelodocumento", "situacao", "cnpjdoemitente", "valortotalnota")
    if any(k not in cab for k in req):
        return None

    def g(lin, k):
        i = cab.get(k)
        return lin[i] if i is not None and i < len(lin) else None
    grupos = {}
    for lin in linhas[1:]:
        if _vazia(lin):
            continue
        es = str(g(lin, "tipodeoperacaoentradaousaida") or "S").strip().upper()
        if es not in ("S", ""):
            continue
        mod = str(g(lin, "modelodocumento") or "").strip()
        tipo = "nfce" if mod == "65" else "saidas" if mod == "55" else None
        if tipo is None:
            continue
        comp = comp_de_mmaaaa(g(lin, "periododereferencia")) or comp_de_data(g(lin, "dataemissao"))
        cnpj = digitos(g(lin, "cnpjdoemitente")).zfill(14) if digitos(g(lin, "cnpjdoemitente")) else ""
        chave = (cnpj, comp, tipo)
        r = grupos.get(chave)
        if r is None:
            r = grupos[chave] = _rel(caminho, tipo, "SC (.xlsx)", cnpj, comp, g(lin, "nomeemitente"))
            r["_outras"] = {}
        sit = str(g(lin, "situacao") or "").strip()
        num = g(lin, "numerodocumento")
        nota = {"numero": str(int(num)) if isinstance(num, float) and num.is_integer() else str(num or ""),
                "chave": str(g(lin, "chaveacesso") or ""), "valor": valor(g(lin, "valortotalnota")) or 0.0,
                "situacao": sit}
        if sit.lower() in ("autorizado", "autorizada"):
            r["notas"].append(nota)
            r["total"] += nota["valor"]
        else:
            r["_outras"].setdefault(sit or "(vazia)", []).append(nota)
    out = []
    for r in grupos.values():
        for sit, ns in r.pop("_outras").items():
            r["avisos"].append(f"{len(ns)} nota(s) com situação \"{sit}\" não somada(s) "
                               f"(só \"Autorizado\" é somada): R$ {sum(n['valor'] for n in ns):,.2f}")
        r["total"] = round(r["total"], 2)
        out.append(r)
    return out


RE_TOT_SERV = re.compile(r"VALOR DOS SERVI[ÇC]OS\s*:?\s*(R\$\s*[\d.,]+)?", re.I)
RE_TOT_EXT = re.compile(r"Valor dos servi[çc]os para o exterior\s*:?\s*(R\$\s*[\d.,]+)?", re.I)


def _totais_bloco(linhas):
    """Procura no bloco TOTAIS o 'VALOR DOS SERVIÇOS' e o 'Valor dos serviços para o exterior'."""
    serv = ext = None
    for lin in linhas:
        cels = [str(c).strip() for c in lin if c is not None and str(c).strip()]
        for i, c in enumerate(cels):
            for rx, nome in ((RE_TOT_EXT, "ext"), (RE_TOT_SERV, "serv")):
                m = rx.match(c)
                if not m:
                    continue
                v = valor(m.group(1)) if m.group(1) else (valor(cels[i + 1]) if i + 1 < len(cels) else None)
                if nome == "ext" and ext is None:
                    ext = v
                elif nome == "serv" and serv is None and not RE_TOT_EXT.match(c):
                    serv = v
                break
    return serv, ext


def _linhas_dados(linhas, inicio):
    """Dados da linha `inicio` até a primeira linha vazia; o resto é o bloco de totais."""
    dados, fim = [], len(linhas)
    for i in range(inicio, len(linhas)):
        if _vazia(linhas[i]):
            fim = i
            break
        dados.append(linhas[i])
    return dados, linhas[fim:]


def ler_xlsx_nfse(caminho, linhas):
    titulo = str((linhas[0] or [None])[0] or "")
    m = re.match(r"\s*Relat[óo]rio (Prestados|Tomados)\s*-\s*(.*?)\s*-\s*Compet[êe]ncia\s*(\d{1,2}/\d{4})", titulo, re.I)
    if not m or len(linhas) < 2:
        return None
    prestados = m.group(1).lower().startswith("prest")
    cab = _cab(linhas[1])
    dados, resto = _linhas_dados(linhas, 2)
    r = _rel(caminho, "nfse" if prestados else "nfse_tomados", "NFS-e (.xlsx)", None,
             comp_de_mmaaaa(m.group(3)), m.group(2))

    def g(lin, *ks):
        for k in ks:
            i = cab.get(k.lower())
            if i is not None and i < len(lin):
                return lin[i]
        return None
    soma = soma_ext = 0.0
    for lin in dados:
        canc = sim(g(lin, "Cancelada"))
        ext = sim(g(lin, "Exterior"))
        v = valor(g(lin, "Vl. Serviço")) or 0.0
        r["notas"].append({"numero": str(g(lin, "Número") or "").strip(), "serie": str(g(lin, "Série") or "").strip(),
                           "chave": str(g(lin, "Chave NFSe") or "").strip(), "valor": v, "cancelada": canc,
                           "exterior": ext, "substituida": sim(g(lin, "Substituída"))})
        if prestados and not r["cnpj"]:
            r["cnpj"] = digitos(g(lin, "CNPJ Prest.")) or None
        if not prestados and not r["cnpj"]:
            r["cnpj"] = digitos(g(lin, "CNPJ/CPF Toma.")) or None
        if not canc:
            if ext:
                soma_ext += v
            else:
                soma += v
    serv, ext = _totais_bloco(resto)
    if serv is None:
        r["avisos"].append("linha \"VALOR DOS SERVIÇOS\" não encontrada: somei as notas não canceladas")
        serv = soma
    elif abs(serv - soma) > 0.01 and not ext and soma_ext == 0:
        r["avisos"].append(f"\"VALOR DOS SERVIÇOS\" (R$ {serv:,.2f}) diferente da soma das notas "
                           f"não canceladas (R$ {soma:,.2f}); usei o total do relatório")
    r["total"] = round(serv or 0.0, 2)
    r["exterior"] = round(ext if ext is not None else soma_ext, 2)
    return [r]


def ler_xlsx_retroativas(caminho, linhas):
    titulo = str((linhas[0] or [None])[0] or "")
    if not re.match(r"\s*Relat[óo]rio Retroativas", titulo, re.I) or len(linhas) < 2:
        return None
    cab = _cab(linhas[1])
    if "cnpj empresa" not in cab:
        return None
    dados, _ = _linhas_dados(linhas, 2)

    def g(lin, k):
        i = cab.get(k.lower())
        return lin[i] if i is not None and i < len(lin) else None
    r = _rel(caminho, "retroativas", "NFS-e retroativas (.xlsx)", None, comp_de_mmaaaa(titulo))
    for lin in dados:
        cnpj_emp = digitos(g(lin, "CNPJ Empresa"))
        prest, toma = digitos(g(lin, "CNPJ Prest.")), digitos(g(lin, "CNPJ/CPF Toma."))
        # de qual lado a empresa está é pelo CNPJ (a coluna Tipo nem sempre confere)
        if cnpj_emp and cnpj_emp == prest:
            tipo = "prestada"
        elif cnpj_emp and cnpj_emp == toma:
            tipo = "tomada"
        else:
            tipo = "prestada" if str(g(lin, "Tipo") or "").lower().startswith("prest") else "tomada"
        r["notas"].append({
            "empresa": str(g(lin, "Empresa") or "").strip(), "cnpj_empresa": cnpj_emp,
            "numero": str(g(lin, "Número") or "").strip(), "serie": str(g(lin, "Série") or "").strip(),
            "chave": str(g(lin, "Chave NFSe") or "").strip(), "data": str(g(lin, "Data") or "").strip(),
            "competencia": comp_de_data(g(lin, "Data")), "emissao": str(g(lin, "Emissão") or "").strip(),
            "contraparte": str(g(lin, "Tomador" if tipo == "prestada" else "Prestador") or "").strip(),
            "valor": valor(g(lin, "Vl. Serviço")) or 0.0, "cancelada": sim(g(lin, "Cancelada")),
            "exterior": sim(g(lin, "Exterior")), "tipo": tipo})
    return [r]


def ler_xlsx(caminho):
    abas = _linhas_xlsx(caminho)
    for nome, linhas in abas.items():
        if not linhas:
            continue
        a1 = str((linhas[0] or [None])[0] or "").strip()
        if a1.lower() == "periododereferencia":
            return ler_xlsx_sc(caminho, linhas)
        if re.match(r"Relat[óo]rio Retroativas", a1, re.I):
            return ler_xlsx_retroativas(caminho, linhas)
        if re.match(r"Relat[óo]rio (Prestados|Tomados)", a1, re.I):
            return ler_xlsx_nfse(caminho, linhas)
    return None


# --------------------------------------------------------------------------
# PDF de NFS-e
# --------------------------------------------------------------------------
RE_LINHA_PDF = re.compile(r"^(\d+)\s+(\d{2}/\d{2}/\d{4})\s+(\d{2}/\d{2}/\d{4})\s+(.*?)\s+R\$\s*([\d.,]+)(.*)$")


def texto_pdf(caminho):
    from pypdf import PdfReader
    return "\n".join((p.extract_text() or "") for p in PdfReader(caminho).pages)


def ler_texto_pdf_nfse(caminho, texto):
    m = re.search(r"Relat[óo]rio de NFS-?e\s*-\s*(Prestados|Tomados)", texto, re.I)
    if not m:
        return None
    prestados = m.group(1).lower().startswith("prest")
    cnpj = re.search(r"CNPJ:\s*([\d./-]{14,18})", texto)
    comp = re.search(r"Compet[êe]ncia:\s*(\d{1,2}/\d{4})", texto, re.I)
    nome = re.search(r"^(.*?)\s+CNPJ:", texto, re.M)
    r = _rel(caminho, "nfse" if prestados else "nfse_tomados", "NFS-e (.pdf)", cnpj.group(1) if cnpj else None,
             comp_de_mmaaaa(comp.group(1)) if comp else None, nome.group(1).strip() if nome else None)
    soma = 0.0
    for ln in texto.splitlines():
        lm = RE_LINHA_PDF.match(ln.strip())
        if not lm:
            continue
        cauda = re.split(r"R\$\s*[\d.,]+", lm.group(6))[-1].strip()
        canc = cauda.lower().startswith("sim")
        v = valor(lm.group(5)) or 0.0
        r["notas"].append({"numero": lm.group(1), "valor": v, "cancelada": canc})
        if not canc:
            soma += v
    serv = RE_TOT_SERV.search(texto)
    ext = RE_TOT_EXT.search(texto)
    if serv and serv.group(1):
        r["total"] = round(valor(serv.group(1)) or 0.0, 2)
    else:
        r["total"] = round(soma, 2)
        r["avisos"].append("linha \"VALOR DOS SERVIÇOS\" não encontrada no PDF: somei as notas não canceladas")
    r["exterior"] = round(valor(ext.group(1)) or 0.0, 2) if ext and ext.group(1) else 0.0
    return [r]


# --------------------------------------------------------------------------
# Entrada geral
# --------------------------------------------------------------------------
_CACHE = {}


def ler_arquivo(caminho):
    """Lê um arquivo. Devolve a lista de relatórios encontrados ou None se o formato não for reconhecido.
    Erro de leitura vira um relatório do tipo "erro"."""
    try:
        st = os.stat(caminho)
    except OSError as e:
        return [dict(_rel(caminho, "erro", ""), avisos=[f"não consegui abrir: {e}"])]
    chave = (os.path.abspath(caminho), st.st_mtime, st.st_size)
    if chave in _CACHE:
        return _CACHE[chave]
    ext = os.path.splitext(caminho)[1].lower()
    try:
        if st.st_size > MAX_BYTES:
            res = None
        elif ext in (".txt", ".csv"):
            with open(caminho, "rb") as f:
                bruto = f.read()
            try:
                texto = bruto.decode("utf-8")
            except UnicodeDecodeError:
                texto = bruto.decode("latin-1")
            res = ler_txt_rs(caminho, texto)
        elif ext == ".xlsx":
            res = ler_xlsx(caminho)
        elif ext == ".pdf":
            res = ler_texto_pdf_nfse(caminho, texto_pdf(caminho))
        else:
            res = None
    except Exception as e:  # arquivo aberto no Excel, corrompido etc.
        res = [dict(_rel(caminho, "erro", ""), avisos=[f"erro ao ler: {e}"])]
    if len(_CACHE) > 2000:
        _CACHE.clear()
    _CACHE[chave] = res
    return res


def arquivos_da_pasta(pasta):
    out = []
    for raiz, dirs, nomes in os.walk(pasta):
        dirs.sort()
        for n in sorted(nomes):
            if n.lower().endswith(EXTENSOES) and not n.startswith("~$"):
                out.append(os.path.join(raiz, n))
                if len(out) >= MAX_ARQUIVOS:
                    return out
    return out


NOMES_TIPO = {"saidas": "Saídas (NF-e)", "nfce": "NFC-e de saídas", "nfse": "Serviços prestados (NFS-e)",
              "nfse_tomados": "Serviços tomados (NFS-e)", "retroativas": "NFS-e retroativas", "erro": "Erro"}


def conferir_pasta(pasta, cnpj, comp):
    """Soma o faturamento da empresa (`cnpj`) na competência (`comp` AAAA-MM) pelos relatórios da pasta.
    Saídas e NFC-e: total das notas normais/autorizadas (sem repetir a mesma chave em dois arquivos).
    NFS-e prestados: "VALOR DOS SERVIÇOS" (já sem canceladas e sem exterior) + "Valor dos serviços para o exterior".
    Se o mesmo relatório de NFS-e estiver em .xlsx e em .pdf, conta só um (o .xlsx)."""
    cnpj = digitos(cnpj)
    res = {"pasta": pasta, "existe": bool(pasta) and os.path.isdir(pasta), "arquivos": [], "saidas": 0.0, "nfce": 0.0,
           "nfse": 0.0, "exterior": 0.0, "total_interno": 0.0, "total": 0.0, "avisos": [], "nfse_numeros": set(),
           "tem_nfse": False, "tem_algum": False}
    if not res["existe"]:
        return res
    chaves = set()
    nfse_vistos = {}
    # .xlsx antes de .pdf: se o mesmo relatório de NFS-e estiver nos dois, vale o .xlsx
    for caminho in sorted(arquivos_da_pasta(pasta), key=lambda c: (c.lower().endswith(".pdf"), c.lower())):
        nome = os.path.relpath(caminho, pasta)
        rels = ler_arquivo(caminho)
        if rels is None:
            res["arquivos"].append({"nome": nome, "tipo": "", "obs": "formato não reconhecido (ignorado)"})
            continue
        for r in rels:
            item = {"nome": nome, "tipo": NOMES_TIPO.get(r["tipo"], r["tipo"]), "comp": r["competencia"],
                    "valor": None, "obs": "; ".join(r["avisos"])}
            res["arquivos"].append(item)
            if r["tipo"] in ("erro", "retroativas", "nfse_tomados"):
                if r["tipo"] != "erro":
                    item["obs"] = (item["obs"] + "; " if item["obs"] else "") + "não entra no faturamento"
                continue
            if cnpj and r["cnpj"] and r["cnpj"].zfill(14) != cnpj.zfill(14):
                item["obs"] = f"de outro CNPJ ({r['cnpj']}): ignorado"
                continue
            if r["competencia"] and r["competencia"] != comp:
                item["obs"] = f"de outra competência ({r['competencia'][5:]}/{r['competencia'][:4]}): ignorado"
                continue
            if r["tipo"] in ("saidas", "nfce"):
                novas = [n for n in r["notas"] if not n.get("chave") or n["chave"] not in chaves]
                repetidas = len(r["notas"]) - len(novas)
                chaves.update(n["chave"] for n in novas if n.get("chave"))
                v = round(sum(n["valor"] for n in novas), 2)
                res[r["tipo"]] += v
                item["valor"] = v
                if repetidas:
                    item["obs"] = (item["obs"] + "; " if item["obs"] else "") + \
                        f"{repetidas} nota(s) já contada(s) em outro arquivo"
                res["tem_algum"] = True
            elif r["tipo"] == "nfse":
                res["tem_nfse"] = res["tem_algum"] = True
                res["nfse_numeros"].update(n["numero"] for n in r["notas"] if n.get("numero"))
                ja = nfse_vistos.get((r["cnpj"] or cnpj, r["competencia"]))
                if ja is not None:
                    item["obs"] = f"mesmo relatório de NFS-e já contado em {ja}"
                    continue
                nfse_vistos[(r["cnpj"] or cnpj, r["competencia"])] = nome
                res["nfse"] += r["total"]
                res["exterior"] += r["exterior"]
                item["valor"] = round(r["total"] + r["exterior"], 2)
                if r["exterior"]:
                    item["obs"] = (item["obs"] + "; " if item["obs"] else "") + \
                        f"inclui R$ {r['exterior']:,.2f} para o exterior"
    for k in ("saidas", "nfce", "nfse", "exterior"):
        res[k] = round(res[k], 2)
    res["total_interno"] = round(res["saidas"] + res["nfce"] + res["nfse"], 2)
    res["total"] = round(res["total_interno"] + res["exterior"], 2)
    return res
