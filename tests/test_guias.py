import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import guias  # noqa: E402

HOJE = date(2026, 12, 17)
PASTA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "guias_teste")

# Resultados esperados das guias reais (rodam se os PDFs estiverem em guias_teste\)
ESPERADO = {
    "DAS_11-2026.pdf": ("DAS", "21/12/2026", None),
    "INSS_Retido_11-2026.pdf": ("DARF", "18/12/2026", None),
    "DIFALI_0003.pdf": ("GA-RS", "25/01/2027", "23/01/2027"),
    "DIFALI_03-2026_Filial_0004.pdf": ("GA-RS", "25/05/2026", "23/05/2026"),
    "DIFALI_11-2026.pdf": ("DARE-SC", "11/01/2027", None),
    "ISS_Retido_11-2026.pdf": ("BOLETO", "10/12/2026", None),
}


class TextosSinteticos(unittest.TestCase):
    def test_das(self):
        t = ("Documento de Arrecadação do Simples Nacional Período de Apuração Novembro/2026 "
             "Data de Vencimento 20/12/2026 emitido em 17/12/2026 10:00 Pagar até: 21/12/2026 ... Pagar até: 21/12/2026")
        self.assertEqual(guias.ler_vencimento(t, HOJE), {"tipo": "DAS", "vencimento": "21/12/2026"})

    def test_das_palavras_juntas(self):
        t = "DocumentodeArrecadaçãodoSimplesNacional Pagarate:21/12/2026"
        self.assertEqual(guias.ler_vencimento(t, HOJE)["vencimento"], "21/12/2026")

    def test_darf_datas_diferentes_da_erro(self):
        t = "Documento de Arrecadação de Receitas Federais Pagar até: 18/12/2026 Pagar até: 19/12/2026"
        r = guias.ler_vencimento(t, HOJE)
        self.assertEqual(r["tipo"], "DARF")
        self.assertIn("erro", r)

    def test_darf_sem_rotulo_da_erro(self):
        r = guias.ler_vencimento("Documento de Arrecadação de Receitas Federais 18/12/2026", HOJE)
        self.assertIn("erro", r)

    def test_ga_rs_data_antes_do_rotulo(self):
        t = ("Guia de Arrecadação - GA Estado do Rio Grande do Sul Referência 112026 "
             "23/01/2027 Data Vencimento Documento válido para pagamento até 25/01/2027 "
             "Guia de Arrecadação - GA 23/01/2027 25/01/2027")
        self.assertEqual(guias.ler_vencimento(t, HOJE),
                         {"tipo": "GA-RS", "vencimento": "25/01/2027", "data_vencimento_guia": "23/01/2027"})

    def test_ga_rs_soft_hyphen(self):
        t = "Guia de Arrecadação \u00ad GA Rio Grande do Sul 23/05/2026 25/05/2026"
        self.assertEqual(guias.ler_vencimento(t, HOJE)["vencimento"], "25/05/2026")

    def test_ga_rs_tres_datas_da_erro(self):
        t = "Guia de Arrecadação - GA Rio Grande do Sul 01/01/2027 23/01/2027 25/01/2027"
        self.assertIn("erro", guias.ler_vencimento(t, HOJE))

    def test_dare_sc(self):
        t = "DARE-SC Estado de Santa Catarina Novembro/2026 Pagarestedocumentoaté 11/01/2027"
        self.assertEqual(guias.ler_vencimento(t, HOJE), {"tipo": "DARE-SC", "vencimento": "11/01/2027"})

    def test_boleto(self):
        t = ("Prefeitura Municipal ISS Vencimento 10/12/2026 "
             "10490.12345 12345.678901 23456.789012 1 16560000001184")
        self.assertEqual(guias.ler_vencimento(t, HOJE), {"tipo": "BOLETO", "vencimento": "10/12/2026"})

    def test_boleto_data_nao_impressa(self):
        t = "Prefeitura 10490.12345 12345.678901 23456.789012 1 16560000001184 Vencimento 11/12/2026"
        self.assertIn("erro", guias.ler_vencimento(t, HOJE))

    def test_boleto_sem_fator(self):
        t = "10490.12345 12345.678901 23456.789012 1 00000000001184"
        self.assertIn("erro", guias.ler_vencimento(t, HOJE))

    def test_desconhecido(self):
        r = guias.ler_vencimento("Contrato de prestação de serviços 10/12/2026", HOJE)
        self.assertEqual(r["tipo"], "DESCONHECIDO")
        self.assertIn("erro", r)

    def test_vazio(self):
        for t in ("", None, "   \n "):
            self.assertIn("erro", guias.ler_vencimento(t, HOJE))

    def test_arquivo_inexistente(self):
        self.assertIn("erro", guias.ler_guia(r"C:\nao\existe.pdf", HOJE))


@unittest.skipUnless(os.path.isdir(PASTA), "PDFs de exemplo não estão em guias_teste")
class GuiasReais(unittest.TestCase):
    def confere(self, extrai):
        for nome, (tipo, venc, ref) in ESPERADO.items():
            arq = os.path.join(PASTA, nome)
            if not os.path.isfile(arq):
                continue
            with self.subTest(arquivo=nome, leitor=extrai.__name__):
                r = guias.ler_vencimento(extrai(arq), HOJE)
                self.assertEqual(r.get("tipo"), tipo, r)
                self.assertEqual(r.get("vencimento"), venc, r)
                self.assertEqual(r.get("data_vencimento_guia"), ref, r)

    def test_pypdf(self):
        def pypdf_(arq):
            return guias.texto_do_pdf(arq)
        self.confere(pypdf_)

    def test_pdfplumber(self):
        try:
            import pdfplumber
        except ImportError:
            self.skipTest("pdfplumber não instalado")

        def pdfplumber_(arq):
            with pdfplumber.open(arq) as pdf:
                return "\n".join(p.extract_text() or "" for p in pdf.pages)
        self.confere(pdfplumber_)


if __name__ == "__main__":
    unittest.main()
