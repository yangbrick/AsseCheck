"""Testes do empréstimo de empresas (v1.17).  Rodar:  python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402


class Emprestimos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        A.DB_PATH = os.path.join(self.tmp, "t.db")
        A.init_db()
        con = A.connect()
        for nome in ("yan", "ana"):
            con.execute("INSERT INTO usuarios(nome, login, senha_hash, perfil, trocar_senha) VALUES(?,?,?,?,0)",
                        (nome.title(), nome, generate_password_hash("x"), "usuario"))
            uid = con.execute("SELECT id FROM usuarios WHERE login=?", (nome,)).fetchone()[0]
            con.execute("INSERT INTO usuario_permissao VALUES(?, 'lote')", (uid,))
        self.yan = con.execute("SELECT id FROM usuarios WHERE login='yan'").fetchone()[0]
        self.ana = con.execute("SELECT id FROM usuarios WHERE login='ana'").fetchone()[0]
        con.execute("INSERT INTO empresas(id, nome) VALUES(1,'Alfa'),(2,'Beta')")
        con.execute("INSERT INTO usuario_empresa VALUES(?,1),(?,2)", (self.yan, self.yan))
        con.commit()
        con.close()
        A.app.config["TESTING"] = True

    def cli(self, login, comp="2027-01"):
        c = A.app.test_client()
        with c.session_transaction() as s:
            s["uid"] = self.yan if login == "yan" else self.ana
            s["_csrf"] = "t"
            s["competencia"] = comp
        return c

    def post(self, c, url, **d):
        d["_csrf"] = "t"
        return c.post(url, data=d)

    def ids_de(self, uid, comp):
        with A.app.test_request_context():
            A.g.user = None
            A.ensure_tarefas(comp)
            return [r["empresa_id"] for r in A.consulta_tarefas(comp, usuario_id=uid)]

    def test_emprestar_e_voltar(self):
        y = self.cli("yan")
        self.post(y, "/emprestimos", acao="emprestar", para_id=self.ana, de="01/2027", ate="02/2027", empresas=["1"])
        self.assertEqual(self.ids_de(self.ana, "2027-01"), [1])
        self.assertEqual(self.ids_de(self.yan, "2027-01"), [2])
        self.assertEqual(self.ids_de(self.ana, "2027-03"), [])       # voltou na competência seguinte
        self.assertEqual(self.ids_de(self.yan, "2027-03"), [1, 2])
        # quem recebeu não mexe fora do período
        a = self.cli("ana", "2027-03")
        self.assertEqual(a.get("/empresa/1").status_code, 403)
        # dono não altera durante o empréstimo
        r = self.post(y, "/empresa/1", acao="iniciar")
        con = A.connect()
        self.assertEqual(con.execute("SELECT status FROM tarefas WHERE empresa_id=1 AND competencia='2027-01'")
                         .fetchone()[0], "pendente")
        # quem recebeu altera dentro do período
        a = self.cli("ana", "2027-01")
        self.post(a, "/empresa/1", acao="iniciar")
        self.assertEqual(con.execute("SELECT status FROM tarefas WHERE empresa_id=1 AND competencia='2027-01'")
                         .fetchone()[0], "andamento")
        con.close()

    def test_cancelar_mantem_comecada(self):
        y = self.cli("yan")
        self.post(y, "/emprestimos", acao="emprestar", para_id=self.ana, de="01/2027", ate="03/2027", empresas=["1", "2"])
        a = self.cli("ana", "2027-01")
        self.post(a, "/empresa/1", acao="iniciar")
        con = A.connect()
        ids = [r[0] for r in con.execute("SELECT id FROM emprestimos")]
        con.close()
        self.post(y, "/emprestimos", acao="cancelar", emp_ids=[str(i) for i in ids])
        self.assertEqual(self.ids_de(self.ana, "2027-01"), [1])   # começada: fica até devolver
        self.assertEqual(self.ids_de(self.ana, "2027-02"), [])    # não começada: voltou
        self.assertEqual(self.ids_de(self.yan, "2027-01"), [2])
        con = A.connect()
        em = con.execute("SELECT id FROM emprestimos WHERE empresa_id=1").fetchone()[0]
        con.close()
        self.post(a, "/emprestimos", acao="devolver", emp_ids=[str(em)])
        self.assertEqual(self.ids_de(self.yan, "2027-01"), [1, 2])

    def test_lote(self):
        y = self.cli("yan")
        self.post(y, "/lote", acao_lote="emprestar", ids=["1", "2"], para_id=self.ana, emp_de="01/2027", emp_ate="01/2027")
        self.assertEqual(self.ids_de(self.ana, "2027-01"), [1, 2])
        self.assertEqual(self.post(y, "/emprestimos").status_code, 302)
        self.assertEqual(y.get("/emprestimos").status_code, 200)
        self.assertEqual(y.get("/empresas").status_code, 200)
        self.assertEqual(y.get("/").status_code, 200)
        a = self.cli("ana", "2027-01")
        self.assertEqual(a.get("/empresa/1").status_code, 200)
        self.assertEqual(a.get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
