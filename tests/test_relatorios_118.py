"""Testes da v1.18 na conferência pela pasta de notas: notas de entrada (E), números pulados, NFS-e mais recente,
limite de subpastas e pasta com muitas subpastas.  Rodar:  python -m unittest discover tests"""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import relatorios as R  # noqa: E402
from test_relatorios import CAB_RS, CAB_SC, CAB_NFSE, linha_rs, sc, nfse, salva_xlsx  # noqa: E402

CNPJ = "11.222.333/0001-81"


def escreve_rs(caminho, linhas):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", newline="") as f:
        f.write("\r\n".join([CAB_RS] + linhas))


def nfse_xlsx(caminho, notas, total):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    salva_xlsx(caminho, "Planilha", [["Relatório Prestados - SERVICOS TESTE LTDA - Competência 11/2026"], CAB_NFSE]
               + notas + [[None], [None, "VALOR DOS SERVIÇOS:", total]])


class V118(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def p(self, *partes):
        return os.path.join(self.d, *partes)

    def test_entrada_rs_fora_da_soma_e_listada(self):
        ent = linha_rs("10/11/26", 55, 172, "800,00").replace(";N;S;", ";N;E;")
        escreve_rs(self.p("RS.txt"), [linha_rs("04/11/26", 55, 171, "1000,00"), ent])
        res = R.conferir_pasta(self.d, CNPJ, "2026-11")
        self.assertEqual(res["saidas"], 1000.0)
        self.assertEqual(len(res["entradas"]), 1)
        self.assertEqual(res["entradas_total"], 800.0)
        self.assertEqual(res["pulados"], [])  # 171 e 172 seguidas (a E conta na sequência)

    def test_entrada_sc(self):
        ent = sc("55", 64, 900)
        ent[3] = "E"
        salva_xlsx(self.p("SC.xlsx"), "Documentos", [CAB_SC, sc("55", 63, 5500), ent])
        res = R.conferir_pasta(self.d, CNPJ, "2026-11")
        self.assertEqual(res["saidas"], 5500.0)
        self.assertEqual(res["entradas_total"], 900.0)

    def test_numeros_pulados(self):
        escreve_rs(self.p("RS.txt"), [linha_rs("04/11/26", 65, 260, "1,00"), linha_rs("04/11/26", 65, 263, "1,00"),
                                      linha_rs("04/11/26", 65, 265, "1,00", sit="C"),
                                      linha_rs("04/11/26", 55, 10, "1,00"), linha_rs("04/11/26", 55, 12, "1,00")])
        res = R.conferir_pasta(self.d, CNPJ, "2026-11")
        pul = {p["tipo"]: p for p in res["pulados"]}
        self.assertEqual(pul["NFC-e"]["faixas"], ["261 a 262", "264"])
        self.assertEqual(pul["NFC-e"]["qtd"], 3)
        self.assertEqual(pul["NF-e"]["faixas"], ["11"])

    def test_nfse_vale_o_mais_recente(self):
        cnpj_serv = "22.333.444/0001-81"
        nfse_xlsx(self.p("a", "velho.xlsx"), [nfse(1, 100)], 100)
        antigo = time.time() - 3600
        os.utime(self.p("a", "velho.xlsx"), (antigo, antigo))
        nfse_xlsx(self.p("b", "novo.xlsx"), [nfse(1, 100), nfse(2, 50), nfse(4, 10)], 160)
        res = R.conferir_pasta(self.d, cnpj_serv, "2026-11")
        self.assertEqual(res["nfse"], 160.0)
        self.assertEqual(res["nfse_arquivo"], os.path.join("b", "novo.xlsx"))
        velho = [a for a in res["arquivos"] if a["nome"].endswith("velho.xlsx")][0]
        self.assertIn("ignorado", velho["obs"])
        self.assertEqual([p["faixas"] for p in res["pulados"] if p["tipo"] == "NFS-e"], [["3"]])

    def test_ate_3_niveis(self):
        escreve_rs(self.p("1", "2", "3", "ok.txt"), [linha_rs("04/11/26", 55, 1, "10,00")])
        escreve_rs(self.p("1", "2", "3", "4", "fundo.txt"), [linha_rs("04/11/26", 55, 2, "20,00")])
        res = R.conferir_pasta(self.d, CNPJ, "2026-11")
        self.assertEqual(res["saidas"], 10.0)

    def test_pasta_com_muitas_subpastas(self):
        for i in range(16):
            os.makedirs(self.p("clientes", f"emp{i}"))
        escreve_rs(self.p("RS.txt"), [linha_rs("04/11/26", 55, 1, "10,00")])
        res = R.conferir_pasta(self.d, CNPJ, "2026-11")
        self.assertIsNotNone(res["pasta_suspeita"])
        self.assertEqual(res["pasta_suspeita"]["qtd"], 16)
        self.assertFalse(res["tem_algum"])
        res = R.conferir_pasta(self.d, CNPJ, "2026-11", pasta_confirmada=True)
        self.assertEqual(res["saidas"], 10.0)
        os.rmdir(self.p("clientes", "emp15"))
        self.assertIsNone(R.conferir_pasta(self.d, CNPJ, "2026-11")["pasta_suspeita"])  # 15 ainda pode


if __name__ == "__main__":
    unittest.main()


class TelaPastaSuspeita(unittest.TestCase):
    def test_pergunta_e_confirma(self):
        import app as A
        from werkzeug.security import generate_password_hash
        tmp = tempfile.mkdtemp()
        A.DB_PATH, A.DATA_DIR = os.path.join(tmp, "t.db"), tmp
        A.init_db()
        pasta = os.path.join(tmp, "notas")
        for i in range(20):
            os.makedirs(os.path.join(pasta, f"emp{i}"))
        with open(os.path.join(pasta, "planilha qualquer.txt"), "w") as f:
            f.write("nada a ver")
        escreve_rs(os.path.join(pasta, "RS.txt"), [linha_rs("04/11/26", 55, 1, "10,00"),
                                                    linha_rs("05/11/26", 55, 3, "5,00").replace(";N;S;", ";N;E;")])
        con = A.connect()
        con.execute("INSERT INTO usuarios(nome, login, senha_hash, perfil, trocar_senha) VALUES('Yan','yan',?,'usuario',0)",
                    (generate_password_hash("x"),))
        uid = con.execute("SELECT id FROM usuarios WHERE login='yan'").fetchone()[0]
        con.execute("INSERT INTO empresas(id, nome, cnpj, anexos, pasta_notas) VALUES(1,'Loja',?,'I',?)", (CNPJ, pasta))
        con.execute("INSERT INTO usuario_empresa VALUES(?,1)", (uid,))
        con.commit()
        con.close()
        c = A.app.test_client()
        with c.session_transaction() as s:
            s["uid"], s["_csrf"], s["competencia"] = uid, "t", "2026-11"
        html = c.get("/empresa/1").get_data(as_text=True)
        self.assertIn("A pasta de notas configurada está correta?", html)
        self.assertIn("Corrigir pasta", html)
        self.assertNotIn("Valor puxado da pasta de notas", html)
        c.post("/empresa/1/pasta_notas_ok", data={"_csrf": "t"})
        html = c.get("/empresa/1").get_data(as_text=True)
        self.assertNotIn("A pasta de notas configurada está correta?", html)
        self.assertIn("Valor puxado da pasta de notas", html)
        self.assertIn("nota(s) de entrada (E)", html)
        self.assertIn("Números de nota pulados", html)
        self.assertIn("formato não reconhecido", html)
        # mudou o caminho: pergunta de novo
        con = A.connect()
        con.execute("UPDATE empresas SET pasta_notas=? WHERE id=1", (pasta + os.sep,))
        con.commit()
        con.close()
        self.assertIn("A pasta de notas configurada está correta?", c.get("/empresa/1").get_data(as_text=True))
