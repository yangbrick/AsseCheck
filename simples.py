"""Cálculo do Simples Nacional (LC 123/2006, Anexos I a V, redação da LC 155/2016, vigência 01/01/2018).

Tabelas conferidas no texto consolidado do Planalto em 14/12/2026:
https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp123.htm

- Alíquota efetiva = (RBT12 x Alíquota nominal - Parcela a deduzir) / RBT12  (art. 18, § 1º-A)
- Receita de exportação: reduz só as parcelas de Cofins, PIS/Pasep, IPI, ICMS e ISS (art. 18, § 14)
- ISS limitado a 5% efetivo; a diferença vai proporcionalmente aos tributos federais (art. 18, § 1º-B, I)
"""

LIMITES = [180_000.00, 360_000.00, 720_000.00, 1_800_000.00, 3_600_000.00, 4_800_000.00]
SUBLIMITE = 3_600_000.00

ANEXOS = {
    "I": "Anexo I - Comércio",
    "II": "Anexo II - Indústria",
    "III": "Anexo III - Serviços",
    "IV": "Anexo IV - Serviços (§ 5º-C)",
    "V": "Anexo V - Serviços (§ 5º-I)",
}

# (alíquota nominal %, parcela a deduzir R$) por faixa 1..6
ALIQUOTAS = {
    "I": [(4.00, 0), (7.30, 5_940), (9.50, 13_860), (10.70, 22_500), (14.30, 87_300), (19.00, 378_000)],
    "II": [(4.50, 0), (7.80, 5_940), (10.00, 13_860), (11.20, 22_500), (14.70, 85_500), (30.00, 720_000)],
    "III": [(6.00, 0), (11.20, 9_360), (13.50, 17_640), (16.00, 35_640), (21.00, 125_640), (33.00, 648_000)],
    "IV": [(4.50, 0), (9.00, 8_100), (10.20, 12_420), (14.00, 39_780), (22.00, 183_780), (33.00, 828_000)],
    "V": [(15.50, 0), (18.00, 4_500), (19.50, 9_900), (20.50, 17_100), (23.00, 62_100), (30.50, 540_000)],
}

T = ("IRPJ", "CSLL", "Cofins", "PIS", "CPP", "IPI", "ICMS", "ISS")


def _r(irpj, csll, cofins, pis, cpp=0.0, ipi=0.0, icms=0.0, iss=0.0):
    return dict(zip(T, (irpj, csll, cofins, pis, cpp, ipi, icms, iss)))


# Percentual de repartição dos tributos por faixa 1..6
REPARTICAO = {
    "I": [_r(5.5, 3.5, 12.74, 2.76, 41.5, icms=34.0), _r(5.5, 3.5, 12.74, 2.76, 41.5, icms=34.0),
          _r(5.5, 3.5, 12.74, 2.76, 42.0, icms=33.5), _r(5.5, 3.5, 12.74, 2.76, 42.0, icms=33.5),
          _r(5.5, 3.5, 12.74, 2.76, 42.0, icms=33.5), _r(13.5, 10.0, 28.27, 6.13, 42.1)],
    "II": [_r(5.5, 3.5, 11.51, 2.49, 37.5, ipi=7.5, icms=32.0)] * 5 +
          [_r(8.5, 7.5, 20.96, 4.54, 23.5, ipi=35.0)],
    "III": [_r(4.0, 3.5, 12.82, 2.78, 43.4, iss=33.5), _r(4.0, 3.5, 14.05, 3.05, 43.4, iss=32.0),
            _r(4.0, 3.5, 13.64, 2.96, 43.4, iss=32.5), _r(4.0, 3.5, 13.64, 2.96, 43.4, iss=32.5),
            _r(4.0, 3.5, 12.82, 2.78, 43.4, iss=33.5), _r(35.0, 15.0, 16.03, 3.47, 30.5)],
    "IV": [_r(18.8, 15.2, 17.67, 3.83, iss=44.5), _r(19.8, 15.2, 20.55, 4.45, iss=40.0),
           _r(20.8, 15.2, 19.73, 4.27, iss=40.0), _r(17.8, 19.2, 18.90, 4.10, iss=40.0),
           _r(18.8, 19.2, 18.08, 3.92, iss=40.0), _r(53.5, 21.5, 20.55, 4.45)],
    "V": [_r(25.0, 15.0, 14.10, 3.05, 28.85, iss=14.0), _r(23.0, 15.0, 14.10, 3.05, 27.85, iss=17.0),
          _r(24.0, 15.0, 14.92, 3.23, 23.85, iss=19.0), _r(21.0, 15.0, 15.74, 3.41, 23.85, iss=21.0),
          _r(23.0, 12.5, 14.10, 3.05, 23.85, iss=23.5), _r(35.0, 15.5, 16.44, 3.56, 29.5)],
}

# Notas oficiais da 5ª faixa dos Anexos III e IV: ISS fixo em 5% e o restante repartido assim
ISS_TETO_F5 = {
    "III": _r(6.02, 5.26, 19.28, 4.18, 65.26),
    "IV": _r(31.33, 32.00, 30.13, 6.54),
}

REDUZ_EXPORTACAO = ("Cofins", "PIS", "IPI", "ICMS", "ISS")


def faixa(rbt12):
    """Índice 0..5 da faixa; None acima de R$ 4,8 milhões."""
    for i, lim in enumerate(LIMITES):
        if rbt12 <= lim + 1e-9:
            return i
    return None


def aliquota_efetiva(anexo, rbt12):
    """Alíquota efetiva em % (até a 6ª faixa)."""
    f = faixa(rbt12)
    if f is None:
        f = 5
    nominal, pd = ALIQUOTAS[anexo][f]
    if rbt12 <= 0:
        return nominal
    return (rbt12 * nominal / 100 - pd) / rbt12 * 100


def reparticao_efetiva(anexo, rbt12):
    """Parcela de cada tributo dentro da alíquota efetiva (em pontos percentuais da receita)."""
    f = faixa(rbt12)
    f = 5 if f is None else f
    ef = aliquota_efetiva(anexo, rbt12)
    rep = REPARTICAO[anexo][f]
    partes = {t: ef * p / 100 for t, p in rep.items()}
    if partes["ISS"] > 5.0 + 1e-9:
        if f == 4 and anexo in ISS_TETO_F5:
            partes = {t: (ef - 5.0) * p / 100 for t, p in ISS_TETO_F5[anexo].items()}
        else:  # regra geral do § 1º-B, I: excesso de ISS vai proporcionalmente aos federais
            excesso = partes["ISS"] - 5.0
            federais = [t for t in ("IRPJ", "CSLL", "Cofins", "PIS", "CPP", "IPI") if partes[t] > 0]
            soma = sum(partes[t] for t in federais) or 1
            for t in federais:
                partes[t] += excesso * partes[t] / soma
        partes["ISS"] = 5.0
    return partes


def calcular(anexo, rbt12, receita_interna, receita_exportacao=0.0, rbt12_externo=None):
    """rbt12 = RBT12 do mercado interno; rbt12_externo = RBT12 da exportação (mercado externo).
    Desde a LC 155/2016 cada mercado tem sua própria faixa: a alíquota da receita de exportação é a do
    RBT12 externo, sem as parcelas de Cofins, PIS, IPI, ICMS e ISS. Sem rbt12_externo, usa o mesmo RBT12."""
    if rbt12_externo is None:
        rbt12_externo = rbt12
    f = faixa(rbt12)
    ef = aliquota_efetiva(anexo, rbt12)
    fx = faixa(rbt12_externo)
    ef_x = aliquota_efetiva(anexo, rbt12_externo)
    partes_x = reparticao_efetiva(anexo, rbt12_externo)
    ef_exp = ef_x - sum(partes_x[t] for t in REDUZ_EXPORTACAO)
    v_int = round(receita_interna * ef / 100, 2)
    v_exp = round(receita_exportacao * ef_exp / 100, 2)
    nominal, pd = ALIQUOTAS[anexo][5 if f is None else f]
    nominal_x, pd_x = ALIQUOTAS[anexo][5 if fx is None else fx]
    return {
        "anexo": anexo,
        "faixa": None if f is None else f + 1,
        "aliquota_nominal": nominal,
        "parcela_deduzir": pd,
        "aliquota_efetiva": ef,
        "faixa_exportacao": None if fx is None else fx + 1,
        "aliquota_nominal_exportacao": nominal_x,
        "parcela_deduzir_exportacao": pd_x,
        "aliquota_efetiva_externo": ef_x,
        "aliquota_exportacao": ef_exp,
        "valor_interno": v_int,
        "valor_exportacao": v_exp,
        "total": round(v_int + v_exp, 2),
    }


def avisos(rbt12, mercado=""):
    """Avisos de limite; `mercado` = "mercado interno" ou "exportação" (cada um tem limite próprio)."""
    nome = f"RBT12 {mercado}" if mercado else "RBT12"
    out = []
    if rbt12 > LIMITES[-1]:
        out.append(f"{nome} acima de R$ 4.800.000,00: excesso de limite do Simples. Verifique o desenquadramento.")
    elif rbt12 > SUBLIMITE:
        out.append(f"{nome} acima do sublimite de R$ 3.600.000,00: ICMS e ISS são recolhidos fora do DAS "
                   "(já descontados da alíquota da 6ª faixa).")
    elif rbt12 > SUBLIMITE * 0.8:
        out.append(f"{nome} acima de 80% do sublimite de R$ 3.600.000,00: acompanhe.")
    return out


def rbt12_proporcional(receitas_anteriores, receita_mes):
    """Empresa em início de atividade (art. 18, § 2º): média dos meses anteriores x 12;
    no 1º mês, a receita do próprio mês x 12."""
    if receitas_anteriores:
        return sum(receitas_anteriores) / len(receitas_anteriores) * 12
    return receita_mes * 12
