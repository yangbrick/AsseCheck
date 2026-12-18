"""Testes da importação de NFS-e retroativas e da conferência pela pasta de notas na tela da empresa (v1.17)."""
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402
from test_relatorios import CAB_NFSE, CAB_RETRO, nfse, salva_xlsx  # noqa: E402


def retro(cnpj, num, data, valor, canc="Não"):
    return ["EMP", cnpj, "🔍", str(num), "1", f"ch{cnpj}{num}", data, "03/12/2026", "EMP LTDA", cnpj, "CLIENTE",
            "99888777000100", valor, canc, "Não", "Prestada"]


class Retroativas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        A.DB_PATH = os.path.join(self.tmp, "t.db")
        A.DATA_DIR = self.tmp
        A.init_db()
        self.pasta = os.path.join(self.tmp, "notas")
        os.makedirs(self.pasta)
        salva_xlsx(os.path.join(self.pasta, "NFSe.xlsx"), "Relatório", [
            ["Relatório Prestados - SERVICOS TESTE LTDA - Competência 11/2026"], CAB_NFSE,
            nfse(34, "R$ 1.000,00"), [], [], ["TOTAIS"], ["VALOR DOS SERVIÇOS:", "R$ 1.000,00"]])
        con = A.connect()
        con.execute("INSERT INTO usuarios(nome, login, senha_hash, perfil, trocar_senha) VALUES('Yan','yan',?,'usuario',0)",
                    (generate_password_hash("x"),))
        self.yan = con.execute("SELECT id FROM usuarios WHERE login='yan'").fetchone()[0]
        con.execute("INSERT INTO empresas(id, nome, cnpj, anexos, pasta_notas) VALUES(1,'Serv','22.333.444/0001-81','III',?),"
                    "(2,'Outra','55.666.777/0001-00','III',NULL)", (self.pasta,))
        con.execute("INSERT INTO usuario_empresa VALUES(?,1),(?,2)", (self.yan, self.yan))
        con.commit()
        con.close()
        self.c = A.app.test_client()
        with self.c.session_transaction() as s:
            s["uid"], s["_csrf"], s["competencia"] = self.yan, "t", "2026-11"

    def planilha(self, linhas):
        caminho = os.path.join(self.tmp, "retro.xlsx")
        salva_xlsx(caminho, "Relatório", [["Relatório Retroativas - Competência 12/2026   |   Por: Yan"], CAB_RETRO]
                   + linhas)
        with open(caminho, "rb") as f:
            return f.read()

    def importa(self, dados):
        return self.c.post("/retroativas", data={"_csrf": "t", "acao": "importar",
                                                 "arquivo": (io.BytesIO(dados), "retro.xlsx")},
                           content_type="multipart/form-data")

    def test_fluxo(self):
        self.c.get("/empresa/2")  # cria as tarefas
        con = A.connect()
        con.execute("UPDATE tarefas SET status='concluida', finalizado_por=?, finalizado_em='2026-12-01 10:00:00' "
                    "WHERE empresa_id=2 AND competencia='2026-11'", (self.yan,))
        con.commit()
        dados = self.planilha([retro("22333444000181", 34, "30/11/2026", "R$ 1.000,00"),
                               retro("22333444000181", 40, "30/11/2026", "R$ 500,00"),
                               retro("55666777000100", 7, "29/11/2026", "R$ 80,00"),
                               retro("12345678000199", 1, "29/11/2026", "R$ 1,00")])
        self.assertEqual(self.importa(dados).status_code, 302)
        self.importa(dados)  # de novo: não duplica
        self.assertEqual(con.execute("SELECT COUNT(*) FROM nfse_retro").fetchone()[0], 4)
        # empresa 2 já finalizada: aviso no início
        html = self.c.get("/").get_data(as_text=True)
        self.assertIn("NFS-e retroativa(s) em empresa(s) que já estavam finalizadas", html)
        # empresa 1 aberta: nota 34 está no relatório, a 40 não
        html = self.c.get("/empresa/1").get_data(as_text=True)
        self.assertIn("Está no relatório da pasta de notas", html)
        self.assertIn("Não está no relatório da pasta de notas", html)
        self.assertIn("Conferência pela pasta de notas", html)
        self.assertIn("nota(s) 40", html)
        # ciente
        rid = con.execute("SELECT id FROM nfse_retro WHERE empresa_id=2").fetchone()[0]
        self.c.post("/retroativas", data={"_csrf": "t", "acao": "ciente", "retro_ids": [str(rid)]})
        self.assertNotIn("já estavam finalizadas", self.c.get("/").get_data(as_text=True))
        self.assertEqual(self.c.get("/retroativas?f=todas").status_code, 200)
        con.close()


if __name__ == "__main__":
    unittest.main()
