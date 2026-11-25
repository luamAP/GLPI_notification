import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from Manager_db import db_manager


class TestDbManager(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.db"
        self.patcher = patch.object(db_manager, "DB_FILE", self.db_path)
        self.patcher.start()
        db_manager.criar_tabelas()

    def tearDown(self):
        self.patcher.stop()
        self.tmpdir.cleanup()

    def test_deletar_chamado_tabela_invalida_levanta_value_error(self):
        with self.assertRaises(ValueError):
            db_manager.deletar_chamado(1, "invalida")

    def test_deletar_chamado_valido_remove_registro(self):
        db_manager.registrar_notificacao(123, 2, tecnico=False)
        self.assertIsNotNone(db_manager.verificar_notificacao(123))

        db_manager.deletar_chamado(123, "notificacoes_requerentes")
        self.assertIsNone(db_manager.verificar_notificacao(123))


if __name__ == "__main__":
    unittest.main()
