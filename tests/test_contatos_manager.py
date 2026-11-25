import unittest

from Manager_db.contatos_manager import formatar_numero


class TestContatosManager(unittest.TestCase):
    def test_formatar_numero_invalido_ou_vazio(self):
        for invalido in (None, "", "   ", "abc"):
            with self.subTest(telefone=invalido):
                with self.assertRaises(ValueError):
                    formatar_numero(invalido)

    def test_formatar_numero_valido(self):
        self.assertEqual(formatar_numero("92999999999"), "5592999999999")
        self.assertEqual(formatar_numero("(92) 99999-9999"), "5592999999999")


if __name__ == "__main__":
    unittest.main()
