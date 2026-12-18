"""Testes da v1.19: faturamento puxado dos relatórios ao abrir, matriz e filiais pela raiz do CNPJ,
DAS fora do rascunho com faturamento abaixo de R$ 10,00 e nada de rascunho sem imposto a pagar.
Rodar:  python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402
from test_relatorios import CAB_RS, linha_rs  # noqa: E402

COMP = "2026-11"


def escreve_rs(caminho, linhas):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", newline="") as f:
        f.write("\r\n".join([CAB_RS] + linhas))


class V119(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        A.DB_PATH, A.DATA_DIR = os.path.join(self.tmp, "t.db"), self.tmp
        A.init_db()
        self.pasta = os.path.join(self.tmp, "notas")
        escreve_rs(os.path.join(self.pasta, "RS.txt"), [linha_rs("04/11/26", 55, 1, "1000,00"),
                                                         linha_rs("05/11/26", 55, 2, "234,56")])
        con = A.connect()
        con.execute("INSERT INTO usuarios(nome, login, senha_hash, perfil, trocar_senha) VALUES('Yan','yan',?,'admin',0)",
                    (generate_password_hash("x"),))
        self.uid = con.execute("SELECT id FROM usuarios WHERE login='yan'").fetchone()[0]
        con.execute("INSERT INTO empresas(id, nome, cnpj, anexos, pasta_notas) VALUES"
                    "(1,'Loja Matriz','11.222.333/0001-81','I',?),"
                    "(2,'Loja Filial 2','11.222.333/0002-62','I',''),"
                    "(3,'Loja Filial 3','11222333000343','I',''),"
                    "(4,'Outra','99.888.777/0001-00','III','')", (self.pasta,))
        for i in (1, 2, 3, 4):
            con.execute("INSERT INTO usuario_empresa VALUES(?,?)", (self.uid, i))
        con.commit()
        con.close()
        A.app.config["TESTING"] = True
        self.c = A.app.test_client()
        with self.c.session_transaction() as s:
            s["uid"], s["_csrf"], s["competencia"] = self.uid, "t", COMP

    def fat(self, eid, valor, anexo="I"):
        return self.c.post(f"/empresa/{eid}/faturamento", data={"_csrf": "t", "campo": f"interna_{anexo}",
                                                                 "valor": valor}).get_json()

    def ctx(self, fn):
        with A.app.test_request_context():
            A.g.user = A.db().execute("SELECT * FROM usuarios WHERE id=?", (self.uid,)).fetchone()
            return fn()

    def emp_t(self, eid):
        e = A.db().execute("SELECT * FROM empresas WHERE id=?", (eid,)).fetchone()
        return e, A.get_tarefa(eid, COMP)

    def test_faturamento_vem_dos_relatorios_e_pode_mudar(self):
        self.c.get("/empresa/1")
        con = A.connect()
        v = con.execute("SELECT f.receita_interna FROM faturamento f JOIN tarefas t ON t.id=f.tarefa_id "
                        "WHERE t.empresa_id=1").fetchone()[0]
        self.assertEqual(v, 1234.56)
        self.assertEqual(con.execute("SELECT status FROM tarefas WHERE empresa_id=1").fetchone()[0], "pendente")
        con.close()
        self.fat(1, "1.000,00")   # a pessoa muda: ao abrir de novo, fica o que ela pôs
        self.c.get("/empresa/1")
        con = A.connect()
        self.assertEqual(con.execute("SELECT f.receita_interna FROM faturamento f JOIN tarefas t ON t.id=f.tarefa_id "
                                     "WHERE t.empresa_id=1").fetchone()[0], 1000.0)
        con.close()

    def test_dois_anexos_divide_por_tipo_ou_avisa(self):
        e = {"exportacao": 0}
        n = {"saidas": 100.0, "nfce": 50.0, "nfse": 30.0, "exterior": 0.0}
        self.assertEqual(A.faturamento_pelos_relatorios(e, ["I", "III"], n), {"I": (150.0, 0), "III": (30.0, 0)})
        self.assertIsNone(A.faturamento_pelos_relatorios(e, ["III", "V"], n))   # nunca adivinha
        self.assertIsNone(A.faturamento_pelos_relatorios(e, ["I", "II"], n))
        self.assertEqual(A.faturamento_pelos_relatorios(e, ["III"], n), {"III": (180.0, 0)})
        n2 = {"saidas": 0, "nfce": 0, "nfse": 30.0, "exterior": 20.0}
        self.assertEqual(A.faturamento_pelos_relatorios({"exportacao": 1}, ["I", "III"], n2), {"III": (30.0, 20.0)})

    def test_grupo_matriz_filiais_e_proximo(self):
        def f():
            m, _ = self.emp_t(1)
            f3, _ = self.emp_t(3)
            o, _ = self.emp_t(4)
            self.assertEqual([e["id"] for e in A.grupo_cnpj(f3)], [1, 2, 3])
            self.assertEqual(A.matriz_de(f3)["id"], 1)
            self.assertIsNone(A.matriz_de(m))
            self.assertEqual([e["id"] for e in A.filiais_de(m)], [2, 3])
            self.assertEqual(A.proxima_do_grupo(f3)["id"], 2)
            self.assertEqual(A.proxima_do_grupo(self.emp_t(2)[0])["id"], 1)
            self.assertIsNone(A.proxima_do_grupo(m))
            self.assertEqual(A.grupo_cnpj(o), [])
        self.ctx(f)
        h3 = self.c.get("/empresa/3").get_data(as_text=True)
        self.assertIn("Próximo: filial", h3)
        self.assertIn('href="/empresa/2"', h3)
        self.assertIn("Filial: não gera rascunho", h3)
        h2 = self.c.get("/empresa/2").get_data(as_text=True)
        self.assertIn("Próximo: matriz", h2)
        self.assertNotIn("Próximo:", self.c.get("/empresa/1").get_data(as_text=True))

    def test_matriz_soma_filiais(self):
        self.fat(2, "500,00")
        self.fat(3, "265,44")
        r = self.fat(1, "1.234,56")
        self.assertIn("Soma de todas", r["html"])
        self.assertIn("R$ 2.000,00", r["html"])

        def f():
            m, t = self.emp_t(1)
            p = A.painel_simples(m, t, com_notas=False)
            self.assertEqual(p["receita_mes"], 2000.0)
            self.assertEqual(p["receita_propria"], 1234.56)
            self.assertEqual([x["total"] for x in p["filiais"]], [500.0, 265.44])
            # DAS da matriz sai da soma (1ª faixa do Anexo I, 4%, com RBT12 proporcional)
            self.assertAlmostEqual(p["total"], 80.0, places=2)
            f2, t2 = self.emp_t(2)
            self.assertEqual(A.motivo_sem_rascunho(t2, f2)[:6], "filial")
            self.assertTrue(A.painel_simples(f2, t2, com_notas=False)["matriz"])
        self.ctx(f)
        html = self.c.get("/empresa/2").get_data(as_text=True)
        self.assertIn("O DAS é calculado na matriz", html)
        self.assertNotIn("DAS estimado", html)

    def test_faturamento_abaixo_de_10_e_sem_imposto(self):
        self.fat(4, "9,99", "III")

        def f():
            e, t = self.emp_t(4)
            self.assertTrue(A.das_fora(t, e))
            self.assertEqual(A.impostos_a_pagar(t, e), set())
            self.assertTrue(A.motivo_sem_rascunho(t, e).startswith("nenhum imposto a pagar"))
        self.ctx(f)
        self.fat(4, "10,00", "III")

        def f2():
            e, t = self.emp_t(4)
            self.assertFalse(A.das_fora(t, e))
            self.assertIn("DAS", A.impostos_a_pagar(t, e))
            self.assertIsNone(A.motivo_sem_rascunho(t, e))
        self.ctx(f2)

    def test_abaixo_de_10_com_outro_imposto_gera_sem_das(self):
        con = A.connect()
        con.execute("INSERT INTO checklist_itens(descricao, grupo, ordem, ativo, obrigacao, empresa_id) "
                    "VALUES('Apurar DIFAL','Impostos',99,1,'DIFAL',4)")
        iid = con.execute("SELECT id FROM checklist_itens WHERE obrigacao='DIFAL'").fetchone()[0]
        con.commit()
        con.close()
        self.fat(4, "5,00", "III")

        def f():
            e, t = self.emp_t(4)
            A.marcar_item(t, {"id": iid, "descricao": "Apurar DIFAL"}, "ok")
            self.assertEqual(A.impostos_a_pagar(t, e), {"DIFAL"})
            self.assertIsNone(A.motivo_sem_rascunho(t, e))
            A.condicoes_do_modelo = lambda: ["DAS", "DIFAL"]
            r = A.monta_rascunho(t, e, ["DAS", "DIFAL"], {})
            self.assertEqual(r["marcadas"], ["DIFAL"])
        orig = A.condicoes_do_modelo
        try:
            self.ctx(f)
        finally:
            A.condicoes_do_modelo = orig


if __name__ == "__main__":
    unittest.main()
