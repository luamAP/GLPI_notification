import unittest
from unittest.mock import MagicMock, patch

import requests

from Evolution_API import criar_instancia


class TestCriarInstancia(unittest.TestCase):
    def setUp(self):
        criar_instancia.resetar_estado_zumbi()
        criar_instancia._ultimo_restart_evolution = None

    @patch.object(criar_instancia, "obter_estado_instancia", return_value="open")
    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_enviar_mensagem_whatsapp_http_error_loga_status_e_corpo(self, mock_post, mock_estado):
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
        mock_estado.assert_called_once()

    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_enviar_mensagem_whatsapp_numero_vazio_nao_envia(self, mock_post):
        ok = criar_instancia.enviar_mensagem_whatsapp("", "Olá")

        self.assertFalse(ok)
        mock_post.assert_not_called()

    @patch.object(criar_instancia, "obter_estado_instancia", return_value="open")
    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_detecta_estado_zumbi_http_400_connection_closed(self, mock_post, mock_estado):
        resp = MagicMock(
            status_code=400,
            text='{"status":400,"error":"Bad Request","response":{"message":["Error: Connection Closed"]}}',
        )
        mock_post.side_effect = requests.exceptions.HTTPError("400 Client Error", response=resp)

        with self.assertLogs(level="INFO") as logs:
            ok = criar_instancia.enviar_mensagem_whatsapp("92999999999", "Olá")

        self.assertFalse(ok)
        self.assertTrue(criar_instancia.em_estado_zumbi())
        self.assertEqual(criar_instancia._falhas_zumbi_consecutivas, 1)
        joined = "\n".join(logs.output)
        self.assertIn("CRITICAL:", joined)
        self.assertIn("[ESTADO ZUMBI DETECTADO]", joined)
        self.assertIn("docker restart evolution_api", joined)
        mock_estado.assert_called_once()

    @patch.object(criar_instancia, "obter_estado_instancia", return_value="open")
    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_detecta_estado_zumbi_http_500_connection_closed(self, mock_post, mock_estado):
        resp = MagicMock(
            status_code=500,
            text='{"status":500,"error":"Internal Server Error","response":{"message":"Connection Closed"}}',
        )
        mock_post.side_effect = requests.exceptions.HTTPError("500 Server Error", response=resp)

        with self.assertLogs(level="INFO") as logs:
            ok = criar_instancia.enviar_mensagem_whatsapp("92999999999", "Olá")

        self.assertFalse(ok)
        self.assertTrue(criar_instancia.em_estado_zumbi())
        joined = "\n".join(logs.output)
        self.assertIn("CRITICAL:", joined)
        self.assertIn("[ESTADO ZUMBI DETECTADO]", joined)
        mock_estado.assert_called_once()

    @patch.object(criar_instancia, "obter_estado_instancia", return_value="open")
    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_estado_zumbi_respeita_cooldown_de_alerta_critico(self, mock_post, mock_estado):
        resp = MagicMock(
            status_code=400,
            text='{"status":400,"error":"Bad Request","response":{"message":["Error: Connection Closed"]}}',
        )
        mock_post.side_effect = requests.exceptions.HTTPError("400 Client Error", response=resp)

        with self.assertLogs(level="INFO") as logs:
            criar_instancia.enviar_mensagem_whatsapp("92999999999", "Msg 1")
            criar_instancia.enviar_mensagem_whatsapp("92999999999", "Msg 2")

        self.assertEqual(criar_instancia._falhas_zumbi_consecutivas, 2)
        criticals = [l for l in logs.output if "CRITICAL:" in l]
        warnings = [l for l in logs.output if "WARNING:" in l and "[ESTADO ZUMBI PERSISTENTE]" in l]
        self.assertEqual(len(criticals), 1)
        self.assertEqual(len(warnings), 1)

    @patch.object(criar_instancia, "obter_estado_instancia", return_value="open")
    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_recuperacao_apos_envio_bem_sucedido_limpa_estado_zumbi(self, mock_post, mock_estado):
        resp_err = MagicMock(
            status_code=400,
            text='{"status":400,"error":"Bad Request","response":{"message":["Error: Connection Closed"]}}',
        )
        resp_ok = MagicMock(status_code=200)
        resp_ok.raise_for_status.return_value = None
        mock_post.side_effect = [
            requests.exceptions.HTTPError("400 Client Error", response=resp_err),
            resp_ok,
        ]

        with self.assertLogs(level="INFO") as logs:
            self.assertFalse(criar_instancia.enviar_mensagem_whatsapp("92999999999", "Falha"))
            self.assertTrue(criar_instancia.em_estado_zumbi())
            self.assertTrue(criar_instancia.enviar_mensagem_whatsapp("92999999999", "Sucesso"))

        self.assertFalse(criar_instancia.em_estado_zumbi())
        self.assertEqual(criar_instancia._falhas_zumbi_consecutivas, 0)
        joined = "\n".join(logs.output)
        self.assertIn("[RECUPERADO]", joined)

    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_connection_closed_em_connecting_ou_close_nao_marca_zumbi(self, mock_post):
        resp = MagicMock(
            status_code=400,
            text='{"status":400,"error":"Bad Request","response":{"message":["Error: Connection Closed"]}}',
        )
        mock_post.side_effect = requests.exceptions.HTTPError("400 Client Error", response=resp)

        with patch.object(criar_instancia, "obter_estado_instancia", return_value="connecting"):
            with self.assertLogs(level="INFO") as logs_conn:
                self.assertFalse(criar_instancia.enviar_mensagem_whatsapp("92999999999", "Olá"))
            self.assertFalse(criar_instancia.em_estado_zumbi())
            self.assertIn("WARNING:", "\n".join(logs_conn.output))
            self.assertNotIn("[ESTADO ZUMBI DETECTADO]", "\n".join(logs_conn.output))

        with patch.object(criar_instancia, "obter_estado_instancia", return_value="close"):
            with self.assertLogs(level="INFO") as logs_close:
                self.assertFalse(criar_instancia.enviar_mensagem_whatsapp("92999999999", "Olá"))
            self.assertFalse(criar_instancia.em_estado_zumbi())
            joined_close = "\n".join(logs_close.output)
            self.assertIn("CRITICAL:", joined_close)
            self.assertNotIn("[ESTADO ZUMBI DETECTADO]", joined_close)

    @patch.object(criar_instancia, "obter_estado_instancia")
    @patch.object(criar_instancia, "EVOLUTION_API_KEY", "test-key")
    @patch.object(criar_instancia, "EVOLUTION_API_URL", "http://evolution.local:8080")
    @patch("Evolution_API.criar_instancia.requests.post")
    def test_erro_http_sem_connection_closed_nao_consulta_estado(self, mock_post, mock_estado):
        resp = MagicMock(status_code=400, text='{"status":400,"error":"Bad Request","response":{"message":"exists: false"}}')
        mock_post.side_effect = requests.exceptions.HTTPError("400 Client Error", response=resp)

        with self.assertLogs(level="ERROR"):
            ok = criar_instancia.enviar_mensagem_whatsapp("92999999999", "Olá")

        self.assertFalse(ok)
        self.assertFalse(criar_instancia.em_estado_zumbi())
        mock_estado.assert_not_called()

    @patch.object(criar_instancia, "obter_estado_instancia", return_value="open")
    def test_garantir_conexao_evolution_com_zumbi_e_open_libera_ciclo(self, mock_estado):
        criar_instancia._estado_zumbi_detectado = True
        criar_instancia._falhas_zumbi_consecutivas = 3

        with self.assertLogs(level="WARNING") as logs:
            ok = criar_instancia.garantir_conexao_evolution()

        self.assertTrue(ok)
        self.assertIn("estado zumbi", "\n".join(logs.output))

    @patch.object(criar_instancia, "obter_estado_instancia", return_value="close")
    def test_garantir_conexao_evolution_com_zumbi_e_close_reseta_e_retorna_false(self, mock_estado):
        criar_instancia._estado_zumbi_detectado = True
        criar_instancia._falhas_zumbi_consecutivas = 3

        with self.assertLogs(level="CRITICAL"):
            ok = criar_instancia.garantir_conexao_evolution()

        self.assertFalse(ok)
        self.assertFalse(criar_instancia.em_estado_zumbi())


if __name__ == "__main__":
    unittest.main()
