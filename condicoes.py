"""Linhas condicionais dos modelos de e-mail.

Um trecho condicional é escrito de duas formas (as duas valem no assunto e no texto):

- no editor: <div class="cond" data-cond="DIFAL">...</div> (aparece destacado, com etiqueta);
- como texto: [[SE:DIFAL]] ... [[FIM]]

Na geração do e-mail, cada trecho entra se a condição estiver marcada e sai se não estiver.
Quando sai, a quebra de linha dele sai junto: nunca sobram linhas vazias, nem duas vazias
seguidas, nem linha vazia no começo/fim. As linhas em branco que o usuário pôs de propósito
continuam (no máximo uma seguida).
"""
import re

MARCA_INI = re.compile(r"\[\[\s*SE\s*:\s*([^\]]+?)\s*\]\]", re.I)
MARCA_FIM = re.compile(r"\[\[\s*FIM\s*\]\]", re.I)
RE_TEXTO = re.compile(r"\[\[\s*SE\s*:\s*([^\]]+?)\s*\]\](.*?)\[\[\s*FIM\s*\]\]", re.I | re.S)
RE_DIV_COND = re.compile(r"<div\b[^>]*\bclass=\"[^\"]*\bcond\b[^\"]*\"[^>]*>", re.I)
RE_DATA_COND = re.compile(r"data-cond=\"([^\"]*)\"", re.I)
SENT = "\x00"  # marca o lugar de um trecho removido


def normaliza(nome):
    return re.sub(r"\s+", " ", (nome or "").strip()).upper()


def _blocos_div(html):
    """Lista (inicio, fim_abertura, fim_total, nome) dos <div class="cond"> de nível mais externo."""
    out = []
    pos = 0
    while True:
        m = RE_DIV_COND.search(html, pos)
        if not m:
            return out
        nome = RE_DATA_COND.search(m.group(0))
        nome = nome.group(1) if nome else ""
        prof, i = 1, m.end()
        tag = re.compile(r"<(/?)div\b[^>]*>", re.I)
        fim = len(html)
        while prof:
            t = tag.search(html, i)
            if not t:
                break
            prof += -1 if t.group(1) else 1
            i = t.end()
            if prof == 0:
                fim = t.end()
        out.append((m.start(), m.end(), fim, nome))
        pos = fim


def condicoes(*textos):
    """Nomes das condições usadas nos textos (na ordem em que aparecem, sem repetir)."""
    vistos, saida = set(), []
    for t in textos:
        achados = [(m.start(), m.group(1)) for m in MARCA_INI.finditer(t or "")]
        achados += [(ini, nome) for ini, _, _, nome in _blocos_div(t or "")]
        for _, nome in sorted(achados):
            n = normaliza(nome)
            if n and n not in vistos:
                vistos.add(n)
                saida.append(nome.strip())
    return saida


def trechos(texto):
    """[(nome, conteúdo)] de cada trecho condicional (para descobrir variáveis próprias de cada condição)."""
    out = [(m.group(1), m.group(2)) for m in RE_TEXTO.finditer(texto or "")]
    for ini, fab, fim, nome in _blocos_div(texto or ""):
        out.append((nome, texto[fab:fim - len("</div>")]))
    return out


# ----------------------------------------------------------------------------------------------
# Texto simples (assunto, versão texto do e-mail)
# ----------------------------------------------------------------------------------------------
def processa_texto(texto, marcadas):
    marcadas = {normaliza(m) for m in marcadas}
    teve_remocao = False

    def troca(m):
        nonlocal teve_remocao
        if normaliza(m.group(1)) in marcadas:
            return m.group(2)
        teve_remocao = True
        return SENT

    t = RE_TEXTO.sub(troca, texto or "")
    t = MARCA_INI.sub("", MARCA_FIM.sub("", t))  # marcadores soltos (sem par) não aparecem no e-mail
    linhas = []
    for ln in t.split("\n"):
        if SENT in ln and not ln.replace(SENT, "").strip():
            continue  # linha que só tinha trechos removidos: sai inteira, com a quebra
        linhas.append(ln.replace(SENT, ""))
    return _limpa_vazias(linhas, "\n")


def _limpa_vazias(linhas, sep):
    saida = []
    for ln in linhas:
        if not ln.strip() and (not saida or not saida[-1].strip()):
            continue  # nunca duas vazias seguidas, nem vazia no começo
        saida.append(ln)
    while saida and not saida[-1].strip():
        saida.pop()
    return sep.join(saida)


# ----------------------------------------------------------------------------------------------
# HTML (texto do e-mail feito no editor)
# ----------------------------------------------------------------------------------------------
BR = r"<br\s*/?>"
VAZIO = rf"(?:\s|&nbsp;|{BR})*"
BLOCO_VAZIO = re.compile(rf"<(div|p)\b[^>]*>{VAZIO}</\1>", re.I)
CONTEINER_REMOVIDO = re.compile(
    rf"<(div|p|li|ul|ol|span|b|i|u|s|strong|em|font|blockquote|h\d)\b[^>]*>(?:\s|&nbsp;|{BR}|{SENT})*{SENT}"
    rf"(?:\s|&nbsp;|{BR}|{SENT})*</\1>", re.I)


def processa_html(html, marcadas):
    marcadas = {normaliza(m) for m in marcadas}
    h = html or ""
    # 1) blocos do editor (<div class="cond">), de fora para dentro
    while True:
        blocos = _blocos_div(h)
        if not blocos:
            break
        partes, pos = [], 0
        for ini, fab, fim, nome in blocos:
            partes.append(h[pos:ini])
            partes.append(h[fab:fim - len("</div>")] if normaliza(nome) in marcadas else SENT)
            pos = fim
        partes.append(h[pos:])
        h = "".join(partes)
    # 2) marcadores digitados [[SE:X]]...[[FIM]]
    h = RE_TEXTO.sub(lambda m: m.group(2) if normaliza(m.group(1)) in marcadas else SENT, h)
    h = MARCA_INI.sub("", MARCA_FIM.sub("", h))
    # 3) elementos que ficaram só com trechos removidos saem inteiros
    while True:
        novo = CONTEINER_REMOVIDO.sub(SENT, h)
        if novo == h:
            break
        h = novo
    # 4) trecho removido no meio de linhas separadas por <br>: leva a quebra junto
    h = re.sub(rf"{SENT}\s*{BR}", "", h, flags=re.I)
    h = re.sub(rf"{BR}(\s*){SENT}(?=\s*(?:</|$))", r"\1", h, flags=re.I)
    h = h.replace(SENT, "")
    return _limpa_vazias_html(h)


def _limpa_vazias_html(h):
    """Linhas vazias: blocos <div>/<p> vazios ou <br><br>. Mantém no máximo uma seguida e
    nenhuma no começo/fim."""
    # sequências de blocos vazios viram um só
    h = re.sub(rf"((?:<(div|p)\b[^>]*>{VAZIO}</\2>\s*)){{2,}}",
               lambda m: BLOCO_VAZIO.search(m.group(0)).group(0), h, flags=re.I)
    # 3 ou mais <br> seguidos = mais de uma linha vazia
    h = re.sub(rf"(?:{BR}\s*){{3,}}", "<br><br>", h, flags=re.I)
    # bloco vazio colado a <br><br> também conta como duas vazias
    h = h.strip()
    while True:
        novo = re.sub(rf"^(?:\s|{BR})+", "", h, flags=re.I)
        novo = re.sub(rf"^{BLOCO_VAZIO.pattern}\s*", "", novo, flags=re.I)
        novo = re.sub(rf"(?:\s|{BR})+$", "", novo, flags=re.I)
        novo = re.sub(rf"\s*{BLOCO_VAZIO.pattern}$", "", novo, flags=re.I)
        if novo == h:
            return h
        h = novo
