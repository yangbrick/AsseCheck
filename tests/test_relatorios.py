"""Testes do leitor de relatórios da pasta de notas (v1.17), com arquivos no formato dos exemplos do escritório
(dados fictícios).  Rodar:  python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import relatorios as R  # noqa: E402
from openpyxl import Workbook  # noqa: E402

CAB_RS = ("dt_Emit;Dt_Ent/Sai;IE_Emit;UF_Emit;CNPJ_Emit;Razao_Social_Emit;IE_Dest/Remet;UF_Dest/Remet;"
          "CNPJ_Dest/Remet;Razao_Social_Dest/Remet;Mod;Serie;Numero;Total_NF-e;Total_BC_ICMS;Total_ICMS;"
          "Total_BC_ICMS_ST;Total_ICMS_ST;Sit;E/S;Chave_NF-e;")


def linha_rs(data, mod, num, total, sit="N", chave=None):
    return (f"{data};;065/0000000;RS;11.222.333/0001-81;LOJA TESTE LTDA;;;;;{mod};1;{num};{total};0,00;0,00;0,00;"
            f"0,00;{sit};S;{chave or ('4326' + str(num).zfill(40))};")


CAB_SC = ["PeriodoDeReferencia", "ModeloDocumento", "TipoDocumento", "TipoDeOperacaoEntradaOuSaida", "Situacao",
          "ChaveAcesso", "DataEmissao", "CnpjOuCpfDoEmitente", "CnpjDoEmitente", "CpfDoEmitente", "IeDoEmitente",
          "NomeEmitente", "UfEmitente", "CnpjOuCpfDoDestinatario", "CnpjDoDestinatario", "CpfDoDestinatario",
          "IeDoDestinatario", "NomeDestinatario", "UfDestinatario", "SerieDocumento", "NumeroDocumento",
          "ValorTotalNota", "ValorTotalISS"]


def sc(mod, num, total, sit="Autorizado"):
    return ["11/2026", mod, "Nfce" if mod == "65" else "Nfe", "S", sit, "4226" + str(num).zfill(40),
            datetime(2026, 11, 3), "11222333000181", "11222333000181", None, "1", "LOJA TESTE LTDA", "SC",
            None, None, None, None, None, None, 1, num, total, 0]


CAB_NFSE = [None, "Número", "Série", "Chave NFSe", "Data", "Emissão", "Prestador", "CNPJ Prest.", "Tomador",
            "CNPJ/CPF Toma.", "Vl. Serviço", "Vl. Líquido", "cStat", "Cancelada", "Data Cancel.", "Substituída", "Tipo"]


def nfse(num, valor, canc="Não"):
    return ["🔍", str(num), "1", "chave" + str(num), "26/11/2026", "26/11/2026", "SERVICOS TESTE LTDA",
            "22333444000181", "CLIENTE X", "99888777000100", valor, valor, "100", canc, "", "Não", "Prestada"]


CAB_RETRO = ["Empresa", "CNPJ Empresa", None, "Número", "Série", "Chave NFSe", "Data", "Emissão", "Prestador",
             "CNPJ Prest.", "Tomador", "CNPJ/CPF Toma.", "Vl. Serviço", "Cancelada", "Exterior", "Tipo"]


def salva_xlsx(caminho, aba, linhas):
    wb = Workbook()
    ws = wb.active
    ws.title = aba
    for ln in linhas:
        ws.append(ln)
    wb.save(caminho)


class Leitor(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def arq(self, nome):
        return os.path.join(self.d, nome)

    def test_rs_txt(self):
        with open(self.arq("NFC-e RS.txt"), "w", newline="") as f:
            f.write("\r\n".join([CAB_RS, linha_rs("04/11/26", 65, 260, "2000,00"), linha_rs("19/11/26", 65, 261, "3000,00"),
                                 linha_rs("13/11/26", 55, 171, "6000,00"), linha_rs("20/11/26", 65, 262, "500,00", sit="C")]))
        rels = R.ler_arquivo(self.arq("NFC-e RS.txt"))
        por = {r["tipo"]: r for r in rels}
        self.assertEqual(por["nfce"]["total"], 5000.0)
        self.assertEqual(por["saidas"]["total"], 6000.0)
        self.assertEqual(por["nfce"]["competencia"], "2026-11")
        self.assertEqual(por["nfce"]["cnpj"], "11222333000181")
        self.assertTrue(por["nfce"]["avisos"])  # situação C não somada

    def test_sc_xlsx(self):
        salva_xlsx(self.arq("NFC-e SC.xlsx"), "Documentos",
                   [CAB_SC, sc("65", 458, 3000), sc("65", 477, 700), sc("55", 62, 0), sc("55", 63, 5500)])
        por = {r["tipo"]: r for r in R.ler_arquivo(self.arq("NFC-e SC.xlsx"))}
        self.assertEqual(por["nfce"]["total"], 3700.0)
        self.assertEqual(por["saidas"]["total"], 5500.0)

    def test_nfse_xlsx_e_pdf(self):
        salva_xlsx(self.arq("NFSe.xlsx"), "Relatório", [
            ["Relatório Prestados - SERVICOS TESTE LTDA - Competência 11/2026   |   Por: AutoConsulta"], CAB_NFSE,
            nfse(34, "R$ 14.526,80"), nfse(35, "R$ 2.000,00"), nfse(36, "R$ 100,00", "Sim"), [], [], ["TOTAIS"],
            ["Total de notas: 2", None, "Total de descontos: R$ 0,00"],
            ["Notas canceladas: 1", None, "Valor das canceladas: R$ 100,00"],
            ["VALOR DOS SERVIÇOS:", "R$ 16.526,80"], ["VALOR LÍQUIDO:", "R$ 16.526,80"], ["Retenções"],
            ["IRRF: R$ 0,00", "PIS: R$ 0,00", "ISSQN Retido: R$ 0,00"]])
        r = R.ler_arquivo(self.arq("NFSe.xlsx"))[0]
        self.assertEqual((r["tipo"], r["total"], r["cnpj"], r["competencia"]), ("nfse", 16526.8, "22333444000181", "2026-11"))
        texto = """Relatório de NFSe
SERVICOS TESTE LTDA CNPJ: 22333444000181
Relatório de NFS-e - Prestados
Filtros aplicados:
· Competência: 11/2026
NOTAS
Num. Data Emissão Contraparte Vl. Serviço ISSQN IRRF CSLL CP PIS Ret. COFINS Ret. Total Ret. Vl. Líquido Cancelada Data Cancel. Substituída Situa...
34 26/11/2026 26/11/2026 CLIENTE X ... R$ 14.526,80 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 14.526,80 Não Não
35 26/11/2026 26/11/2026 CLIENTE X ... R$ 2.000,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 2.000,00 Não Não
36 26/11/2026 26/11/2026 CLIENTE X ... R$ 100,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 0,00 R$ 100,00 Sim 27/11/2026 Não
Total de notas: 2 Total de descontos: R$ 0,00
VALOR DOS SERVIÇOS: R$ 16.526,80
VALOR LÍQUIDO: R$ 16.526,80
"""
        p = R.ler_texto_pdf_nfse("x.pdf", texto)[0]
        self.assertEqual((p["total"], p["cnpj"], p["competencia"]), (16526.8, "22333444000181", "2026-11"))
        self.assertEqual([n["numero"] for n in p["notas"]], ["34", "35", "36"])
        self.assertEqual([n["cancelada"] for n in p["notas"]], [False, False, True])

    def test_conferir_pasta(self):
        with open(self.arq("saidas.txt"), "w") as f:
            f.write("\n".join([CAB_RS, linha_rs("04/11/26", 65, 260, "2000,00"), linha_rs("13/11/26", 55, 171, "6000,00")]))
        # mesmo arquivo copiado: notas com a mesma chave não contam duas vezes
        with open(self.arq("saidas copia.txt"), "w") as f:
            f.write("\n".join([CAB_RS, linha_rs("04/11/26", 65, 260, "2000,00")]))
        with open(self.arq("outra comp.txt"), "w") as f:
            f.write("\n".join([CAB_RS, linha_rs("04/10/26", 65, 200, "999,00")]))
        with open(self.arq("leia-me.txt"), "w") as f:
            f.write("qualquer coisa")
        res = R.conferir_pasta(self.d, "11.222.333/0001-81", "2026-11")
        self.assertEqual((res["nfce"], res["saidas"], res["total"]), (2000.0, 6000.0, 8000.0))
        self.assertTrue(any("não reconhecido" in a["obs"] for a in res["arquivos"]))
        res = R.conferir_pasta(self.d, "99.999.999/0001-99", "2026-11")
        self.assertEqual(res["total"], 0.0)

    def test_retroativas(self):
        salva_xlsx(self.arq("retro.xlsx"), "Relatório", [
            ["Relatório Retroativas - Competência 12/2026   |   Por: Yan"], CAB_RETRO,
            ["SERV TESTE", "22333444000181", "🔍", "40", "1", "ch40", "30/11/2026", "03/12/2026", "SERVICOS TESTE",
             "22333444000181", "CLIENTE", "99888777000100", "R$ 1.000,00", "Não", "Não", "Prestada"],
            ["SERV TESTE", "22333444000181", "🔍", "13", "1", "ch13", "30/11/2026", "03/12/2026", "SERVICOS TESTE",
             "22333444000181", "CLIENTE", "99888777000100", "R$ 20.000,00", "Não", "Não", "Tomada"],
            ["LOJA", "11222333000181", "🔍", "9", "1", "ch9", "31/08/2026", "02/12/2026", "FORNECEDOR",
             "55666777000100", "LOJA", "11222333000181", "R$ 50,00", "Sim", "Não", "Tomada"],
            [], [], ["TOTAIS"], ["IRRF: R$ 1,00", "PIS: R$ 0,00", "ISSQN Retido: R$ 0,00"]])
        r = R.ler_arquivo(self.arq("retro.xlsx"))[0]
        self.assertEqual(r["tipo"], "retroativas")
        self.assertEqual(len(r["notas"]), 3)
        self.assertEqual([n["tipo"] for n in r["notas"]], ["prestada", "prestada", "tomada"])
        self.assertEqual(r["notas"][2]["competencia"], "2026-08")
        self.assertTrue(r["notas"][2]["cancelada"])


if __name__ == "__main__":
    unittest.main()
