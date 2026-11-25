import unittest
from unittest.mock import MagicMock, patch

import requests

from Evolution_API import criar_instancia


class TestCriarInstancia(unittest.TestCase):
    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_enviar_mensagem_whatsapp_http_error_loga_status_e_corpo(self, mock_post):
        resp = MagicMock(status_code=400, text='{"error": "Connection Closed", "statusCode": 428}')
        err = requests.exceptions.HTTPError("400 Client Error", response=resp)
        mock_post.side_effect = err

        with self.assertLogs(level="ERROR") as logs:
            ok = criar_instancia.enviar_mensagem_whatsapp("92999999999", "Olá")

        self.assertFalse(ok)
        self.assertIn("timeout", mock_post.call_args.kwargs)
        self.assertEqual(mock_post.call_args.kwargs["timeout"], criar_instancia.HTTP_TIMEOUT)
        joined = "\n".join(logs.output)
        self.assertIn("400", joined)
        self.assertIn("Connection Closed", joined)

    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_enviar_mensagem_whatsapp_numero_vazio_nao_envia(self, mock_post):
        ok = criar_instancia.enviar_mensagem_whatsapp("", "Olá")

        self.assertFalse(ok)
        mock_post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
