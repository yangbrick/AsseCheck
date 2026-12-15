"""Testes das linhas condicionais do e-mail.  Rodar:  python -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from condicoes import condicoes, processa_html, processa_texto, trechos  # noqa: E402

MODELO = """Prezado cliente,

Seguem as guias:
[[SE:DAS]]Guia DAS, competência 11/2026, vencimento 20/12/2026.[[FIM]]
[[SE:DIFAL]]Guia DIFAL, competência 11/2026, vencimento 15/12/2026.[[FIM]]
[[SE:ICMS]]Guia ICMS, competência 11/2026, vencimento 10/12/2026.[[FIM]]

Qualquer dúvida, estamos à disposição."""

DAS = "Guia DAS, competência 11/2026, vencimento 20/12/2026."
DIFAL = "Guia DIFAL, competência 11/2026, vencimento 15/12/2026."
ICMS = "Guia ICMS, competência 11/2026, vencimento 10/12/2026."
INICIO = "Prezado cliente,\n\nSeguem as guias:\n"
FIM = "\n\nQualquer dúvida, estamos à disposição."


def html_linhas(*linhas):
    """Como o editor grava: uma <div> por linha; linha vazia = <div><br></div>."""
    return "".join(f"<div>{ln}</div>" if ln else "<div><br></div>" for ln in linhas)


def cond(nome, *linhas):
    return f'<div class="cond" data-cond="{nome}">' + html_linhas(*linhas) + "</div>"


HTML = (html_linhas("Prezado cliente,", "", "Seguem as guias:") + cond("DAS", DAS) + cond("DIFAL", DIFAL)
        + cond("ICMS", ICMS) + html_linhas("", "Qualquer dúvida, estamos à disposição."))


def html_esperado(*guias):
    return html_linhas("Prezado cliente,", "", "Seguem as guias:", *guias, "", "Qualquer dúvida, estamos à disposição.")


class Texto(unittest.TestCase):
    def test_exemplo_das_e_icms(self):
        self.assertEqual(processa_texto(MODELO, ["DAS", "ICMS"]), INICIO + DAS + "\n" + ICMS + FIM)

    def test_so_primeiro(self):
        self.assertEqual(processa_texto(MODELO, ["DAS"]), INICIO + DAS + FIM)

    def test_so_ultimo(self):
        self.assertEqual(processa_texto(MODELO, ["icms"]), INICIO + ICMS + FIM)

    def test_so_meio(self):
        self.assertEqual(processa_texto(MODELO, ["DIFAL"]), INICIO + DIFAL + FIM)

    def test_nenhum(self):
        self.assertEqual(processa_texto(MODELO, []), "Prezado cliente,\n\nSeguem as guias:" + FIM)

    def test_todos(self):
        self.assertEqual(processa_texto(MODELO, ["DAS", "DIFAL", "ICMS"]),
                         INICIO + DAS + "\n" + DIFAL + "\n" + ICMS + FIM)

    def test_bloco_com_varias_linhas(self):
        m = "A\n[[SE:X]]linha 1\nlinha 2\nlinha 3[[FIM]]\nB"
        self.assertEqual(processa_texto(m, ["X"]), "A\nlinha 1\nlinha 2\nlinha 3\nB")
        self.assertEqual(processa_texto(m, []), "A\nB")

    def test_bloco_seguido_de_linha_em_branco(self):
        m = "A\n[[SE:X]]x[[FIM]]\n\nB"
        self.assertEqual(processa_texto(m, ["X"]), "A\nx\n\nB")
        self.assertEqual(processa_texto(m, []), "A\n\nB")
        m2 = "A\n\n[[SE:X]]x[[FIM]]\n\nB"  # sem o bloco não podem sobrar duas vazias
        self.assertEqual(processa_texto(m2, []), "A\n\nB")

    def test_bloco_no_comeco_e_no_fim(self):
        m = "[[SE:X]]x[[FIM]]\n\nmeio\n\n[[SE:Y]]y[[FIM]]"
        self.assertEqual(processa_texto(m, []), "meio")
        self.assertEqual(processa_texto(m, ["Y"]), "meio\n\ny")

    def test_mesma_condicao_em_dois_lugares(self):
        assunto = "Guias 11/2026[[SE:DIFAL]] (com DIFAL)[[FIM]]"
        m = "[[SE:DIFAL]]DIFAL no topo[[FIM]]\nTexto\n[[SE:DIFAL]]DIFAL embaixo[[FIM]]"
        self.assertEqual(processa_texto(assunto, ["DIFAL"]), "Guias 11/2026 (com DIFAL)")
        self.assertEqual(processa_texto(assunto, []), "Guias 11/2026")
        self.assertEqual(processa_texto(m, ["DIFAL"]), "DIFAL no topo\nTexto\nDIFAL embaixo")
        self.assertEqual(processa_texto(m, []), "Texto")
        self.assertEqual(condicoes(assunto, m), ["DIFAL"])

    def test_condicoes_e_trechos(self):
        self.assertEqual(condicoes(MODELO), ["DAS", "DIFAL", "ICMS"])
        self.assertIn(("DIFAL", DIFAL), trechos(MODELO))


class Html(unittest.TestCase):
    def test_exemplo_das_e_icms(self):
        self.assertEqual(processa_html(HTML, ["DAS", "ICMS"]), html_esperado(DAS, ICMS))

    def test_so_primeiro(self):
        self.assertEqual(processa_html(HTML, ["DAS"]), html_esperado(DAS))

    def test_so_ultimo(self):
        self.assertEqual(processa_html(HTML, ["ICMS"]), html_esperado(ICMS))

    def test_so_meio(self):
        self.assertEqual(processa_html(HTML, ["DIFAL"]), html_esperado(DIFAL))

    def test_nenhum(self):
        self.assertEqual(processa_html(HTML, []), html_esperado())

    def test_todos(self):
        self.assertEqual(processa_html(HTML, ["DAS", "DIFAL", "ICMS"]), html_esperado(DAS, DIFAL, ICMS))

    def test_bloco_com_varias_linhas(self):
        h = html_linhas("A") + cond("X", "l1", "l2", "l3") + html_linhas("B")
        self.assertEqual(processa_html(h, ["X"]), html_linhas("A", "l1", "l2", "l3", "B"))
        self.assertEqual(processa_html(h, []), html_linhas("A", "B"))

    def test_bloco_seguido_de_linha_em_branco(self):
        h = html_linhas("A") + cond("X", "x") + html_linhas("", "B")
        self.assertEqual(processa_html(h, []), html_linhas("A", "", "B"))
        h2 = html_linhas("A", "") + cond("X", "x") + html_linhas("", "B")
        self.assertEqual(processa_html(h2, []), html_linhas("A", "", "B"))
        self.assertEqual(processa_html(h2, ["X"]), html_linhas("A", "", "x", "", "B"))

    def test_bloco_no_comeco_e_no_fim(self):
        h = cond("X", "x") + html_linhas("", "meio", "") + cond("Y", "y")
        self.assertEqual(processa_html(h, []), html_linhas("meio"))

    def test_mesma_condicao_em_dois_lugares(self):
        h = cond("DIFAL", "topo") + html_linhas("Texto") + cond("difal", "embaixo")
        self.assertEqual(processa_html(h, ["DIFAL"]), html_linhas("topo", "Texto", "embaixo"))
        self.assertEqual(processa_html(h, []), html_linhas("Texto"))

    def test_marcadores_digitados_com_br(self):
        h = "<p>Seguem as guias:<br>[[SE:DAS]]DAS[[FIM]]<br>[[SE:DIFAL]]DIFAL[[FIM]]<br>[[SE:ICMS]]ICMS[[FIM]]</p><p>Fim</p>"
        self.assertEqual(processa_html(h, ["DAS", "ICMS"]), "<p>Seguem as guias:<br>DAS<br>ICMS</p><p>Fim</p>")
        self.assertEqual(processa_html(h, ["ICMS"]), "<p>Seguem as guias:<br>ICMS</p><p>Fim</p>")
        self.assertEqual(processa_html(h, ["DAS"]), "<p>Seguem as guias:<br>DAS</p><p>Fim</p>")
        self.assertEqual(processa_html(h, []), "<p>Seguem as guias:</p><p>Fim</p>")

    def test_paragrafos_inteiros(self):
        h = "<p>Oi</p><p>[[SE:X]]Só se X[[FIM]]</p><p>Tchau</p>"
        self.assertEqual(processa_html(h, []), "<p>Oi</p><p>Tchau</p>")

    def test_condicoes_html(self):
        self.assertEqual(condicoes(HTML), ["DAS", "DIFAL", "ICMS"])


if __name__ == "__main__":
    unittest.main()
