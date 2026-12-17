"""Leitura do vencimento nas guias em PDF (v1.13).

Regra de ouro: nunca adivinhar. Guia não reconhecida ou data incerta voltam com 'erro',
para a guia ser conferida à mão sem travar as outras.

Novos layouts: extrair o texto de ao menos dois exemplos (pypdf e pdfplumber), escolher um texto
fixo que identifique a guia no texto compacto, uma regra sem ambiguidade para a data, e colocar a
regra ANTES da regra genérica de BOLETO, com os exemplos nos testes (tests/test_guias.py).
"""
import re
import unicodedata
from datetime import datetime, date, timedelta

DATA = r'(\d{2}/\d{2}/\d{4})'
LINHA_BOLETO = r'\d{5}\.\d{5}\s+\d{5}\.\d{6}\s+\d{5}\.\d{6}\s+\d\s+(\d{4})\d{10}'


def _d(s):
    return datetime.strptime(s, '%d/%m/%Y').date()


def _f(x):
    return x.strftime('%d/%m/%Y')


def _datas(texto):
    out = set()
    for x in re.findall(DATA, texto):
        try:
            out.add(_d(x))
        except ValueError:
            pass
    return out


def _vencimento_boleto(t, hoje):
    m = re.search(LINHA_BOLETO, t)
    if not m:
        return None, 'linha digitável de boleto não encontrada'
    fator = int(m.group(1))
    if fator == 0:
        return None, 'boleto sem fator de vencimento'
    candidatas = [date(1997, 10, 7) + timedelta(days=fator),
                  date(2025, 2, 22) + timedelta(days=fator - 1000)]
    return min(candidatas, key=lambda c: abs((c - hoje).days)), None


def ler_vencimento(texto_pdf, hoje=None):
    hoje = hoje or date.today()
    t = unicodedata.normalize('NFC', texto_pdf or '').replace('­', '-')
    t = re.sub(r'\s+', ' ', t)                   # texto normal
    c = re.sub(r'\s+', '', t).lower()            # texto compacto, para rótulos
    if not c:
        return {'tipo': 'DESCONHECIDO', 'erro': 'PDF sem texto (escaneado?)'}
    datas_txt = _datas(t)

    if 'documentodearrecadação' in c and 'simplesnacional' in c:
        tipo = 'DAS'
    elif 'documentodearrecadação' in c and 'receitasfederais' in c:
        tipo = 'DARF'
    elif 'guiadearrecadação-ga' in c and 'riograndedosul' in c:
        tipo = 'GA-RS'
    elif 'dare-sc' in c and 'santacatarina' in c:
        tipo = 'DARE-SC'
    elif re.search(LINHA_BOLETO, t):
        tipo = 'BOLETO'
    else:
        return {'tipo': 'DESCONHECIDO', 'erro': 'layout não reconhecido'}

    if tipo in ('DAS', 'DARF'):
        ds = set(re.findall(r'pagarat[eé]:' + DATA, c))
        if len(ds) != 1:
            return {'tipo': tipo, 'erro': f'"Pagar até:" encontrou {sorted(ds) or "nenhuma data"}'}
        return {'tipo': tipo, 'vencimento': ds.pop()}

    if tipo == 'GA-RS':
        ds = sorted(datas_txt)
        if len(ds) not in (1, 2):
            return {'tipo': tipo, 'erro': f'esperava 2 datas, encontrou {len(ds)}'}
        # Decisão do escritório: vale a data mais à frente ("Documento válido para pagamento até")
        return {'tipo': tipo, 'vencimento': _f(ds[-1]), 'data_vencimento_guia': _f(ds[0])}

    if tipo == 'DARE-SC':
        if len(datas_txt) != 1:
            return {'tipo': tipo, 'erro': f'esperava 1 data, encontrou {len(datas_txt)}'}
        return {'tipo': tipo, 'vencimento': _f(next(iter(datas_txt)))}

    venc, erro = _vencimento_boleto(t, hoje)
    if erro:
        return {'tipo': tipo, 'erro': erro}
    if venc not in datas_txt:
        return {'tipo': tipo, 'erro': f'vencimento do código de barras ({_f(venc)}) não aparece impresso na guia'}
    return {'tipo': tipo, 'vencimento': _f(venc)}


def texto_do_pdf(caminho):
    """Texto de todas as páginas (pypdf). Erros de leitura viram texto vazio."""
    try:
        from pypdf import PdfReader
        leitor = PdfReader(caminho)
        return '\n'.join((p.extract_text() or '') for p in leitor.pages)
    except Exception:
        return ''


_cache = {}


def ler_guia(caminho, hoje=None):
    """Lê o PDF (com cache por arquivo + data de modificação) e devolve o resultado de ler_vencimento."""
    import os
    try:
        chave = (os.path.normcase(os.path.abspath(caminho)), os.path.getmtime(caminho), hoje)
    except OSError:
        return {'tipo': 'DESCONHECIDO', 'erro': 'arquivo não encontrado'}
    if chave not in _cache:
        if not caminho.lower().endswith('.pdf'):
            _cache[chave] = {'tipo': 'DESCONHECIDO', 'erro': 'não é PDF'}
        else:
            _cache[chave] = ler_vencimento(texto_do_pdf(caminho), hoje)
    return dict(_cache[chave])
