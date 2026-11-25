import unittest
from unittest.mock import MagicMock, call, patch

import requests

import glpi_monitor


def _fake_response(status_code=200, json_data=None, text=""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.json.return_value = json_data if json_data is not None else {}
    return resp


class TestGlpiMonitor(unittest.TestCase):
    @patch.object(glpi_monitor, "registrar_notificacao")
    @patch.object(glpi_monitor, "enviar_mensagem_whatsapp")
    @patch.object(glpi_monitor, "telefone_do_requerente")
    def test_mensagem_para_requerente_status_ignorado(self, mock_tel, mock_envio, mock_reg):
        for status in (6, 99):
            with self.subTest(status=status):
                res = glpi_monitor.mensagem_para_requerente(100, 10, status, None)
                self.assertEqual(res, "STATUS IGNORADO")
        mock_tel.assert_not_called()
        mock_envio.assert_not_called()
        mock_reg.assert_not_called()

    @patch.object(glpi_monitor, "registrar_notificacao")
    @patch.object(glpi_monitor, "enviar_mensagem_whatsapp", return_value=True)
    @patch.object(glpi_monitor, "telefone_do_requerente", return_value=("92999999999", "Maria"))
    def test_mensagem_para_requerente_status_2_sucesso(self, mock_tel, mock_envio, mock_reg):
        res = glpi_monitor.mensagem_para_requerente(100, 10, 2, "João")
        self.assertEqual(res, "SUCESSO")
        mock_envio.assert_called_once()
        mock_reg.assert_called_once_with(100, 2, False)

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "mensagem_para_requerente")
    @patch.object(glpi_monitor, "status_chamado", return_value=2)
    @patch.object(glpi_monitor, "deletar_chamado")
    @patch.object(glpi_monitor, "obter_token_cache", return_value="tok")
    @patch("glpi_monitor.requests.get")
    def test_verificar_status_chamado_fechado_status_6(
        self, mock_get, mock_tok, mock_del, mock_status_db, mock_msg_req
    ):
        mock_get.return_value = _fake_response(200, {"status": 6, "is_deleted": 0})
        res = glpi_monitor.verificar_status_chamado(50)

        self.assertEqual(res, 6)
        mock_del.assert_has_calls([
            call(50, "chamados_notificados"),
            call(50, "notificacoes_requerentes"),
        ])
        mock_msg_req.assert_not_called()
        self.assertEqual(mock_get.call_args.kwargs["timeout"], glpi_monitor.HTTP_TIMEOUT)

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "mensagem_para_requerente")
    @patch.object(glpi_monitor, "status_chamado", return_value=2)
    @patch.object(glpi_monitor, "deletar_chamado")
    @patch.object(glpi_monitor, "obter_token_cache", return_value="tok")
    @patch("glpi_monitor.requests.get")
    def test_verificar_status_chamado_is_deleted(
        self, mock_get, mock_tok, mock_del, mock_status_db, mock_msg_req
    ):
        mock_get.return_value = _fake_response(200, {"status": 2, "is_deleted": 1})
        res = glpi_monitor.verificar_status_chamado(51)

        self.assertEqual(res, 2)
        mock_del.assert_has_calls([
            call(51, "chamados_notificados"),
            call(51, "notificacoes_requerentes"),
        ])
        mock_msg_req.assert_not_called()

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "deletar_chamado")
    @patch.object(glpi_monitor, "obter_token_cache", return_value="tok")
    @patch("glpi_monitor.requests.get")
    def test_verificar_status_chamado_404(self, mock_get, mock_tok, mock_del):
        mock_get.return_value = _fake_response(404)
        res = glpi_monitor.verificar_status_chamado(52)

        self.assertEqual(res, 0)
        mock_del.assert_has_calls([
            call(52, "chamados_notificados"),
            call(52, "notificacoes_requerentes"),
        ])

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "deletar_chamado")
    @patch.object(glpi_monitor, "obter_token_cache", return_value="tok")
    @patch("glpi_monitor.requests.get")
    def test_verificar_status_chamado_erro_rede(self, mock_get, mock_tok, mock_del):
        for exc in (requests.exceptions.ConnectionError("conn"), requests.exceptions.Timeout("timeout")):
            with self.subTest(exc=type(exc).__name__):
                mock_get.side_effect = exc
                res = glpi_monitor.verificar_status_chamado(53)
                self.assertIsNone(res)
        mock_del.assert_not_called()

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "mensagem_para_requerente")
    @patch.object(glpi_monitor, "status_chamado", return_value=2)
    @patch.object(glpi_monitor, "deletar_chamado")
    @patch.object(glpi_monitor, "iniciar_sessao_glpi")
    @patch.object(glpi_monitor, "obter_token_cache", side_effect=["old", "new"])
    @patch("glpi_monitor.requests.get")
    def test_verificar_status_chamado_401_renova_e_tenta_novamente(
        self, mock_get, mock_tok, mock_iniciar, mock_del, mock_status_db, mock_msg_req
    ):
        mock_get.side_effect = [
            _fake_response(401, text="Unauthorized"),
            _fake_response(200, {"status": 2, "is_deleted": 0}),
        ]

        res = glpi_monitor.verificar_status_chamado(54)

        self.assertEqual(res, 2)
        mock_iniciar.assert_called_once()
        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(mock_get.call_args_list[0].kwargs["headers"]["Session-Token"], "old")
        self.assertEqual(mock_get.call_args_list[1].kwargs["headers"]["Session-Token"], "new")
        for call_item in mock_get.call_args_list:
            self.assertEqual(call_item.kwargs["timeout"], glpi_monitor.HTTP_TIMEOUT)

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "iniciar_sessao_glpi")
    @patch.object(glpi_monitor, "obter_token_cache", side_effect=["old", "new"])
    @patch("glpi_monitor.requests.get")
    def test_verificar_status_chamado_401_duas_vezes(self, mock_get, mock_tok, mock_iniciar):
        mock_get.side_effect = [
            _fake_response(401, text="Unauthorized"),
            _fake_response(401, text="Still unauthorized"),
        ]

        res = glpi_monitor.verificar_status_chamado(55)

        self.assertIsNone(res)
        mock_iniciar.assert_called_once()
        self.assertEqual(mock_get.call_count, 2)

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "obter_token_cache", return_value="tok")
    @patch("glpi_monitor.requests.get")
    def test_verificar_status_chamado_500(self, mock_get, mock_tok):
        mock_get.return_value = _fake_response(500, text="Server error")
        res = glpi_monitor.verificar_status_chamado(56)
        self.assertIsNone(res)

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "mensagem_para_requerente")
    @patch.object(glpi_monitor, "status_chamado", return_value=1)
    @patch.object(glpi_monitor, "deletar_chamado")
    @patch.object(glpi_monitor, "obter_token_cache", return_value="tok")
    @patch("glpi_monitor.requests.get")
    def test_verificar_status_chamado_ticket_user_connection_error(
        self, mock_get, mock_tok, mock_del, mock_status_db, mock_msg_req
    ):
        mock_get.side_effect = [
            _fake_response(200, {"status": 2, "is_deleted": 0}),
            requests.exceptions.ConnectionError("falha ticket_user"),
        ]

        res = glpi_monitor.verificar_status_chamado(57)

        self.assertEqual(res, 2)
        mock_msg_req.assert_not_called()
        for call_item in mock_get.call_args_list:
            self.assertEqual(call_item.kwargs["timeout"], glpi_monitor.HTTP_TIMEOUT)

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "mensagem_para_requerente", return_value="SUCESSO")
    @patch.object(glpi_monitor, "status_chamado", return_value=2)
    @patch.object(glpi_monitor, "deletar_chamado")
    @patch.object(glpi_monitor, "obter_token_cache", return_value="tok")
    @patch("glpi_monitor.requests.get")
    def test_verificar_status_chamado_status_5_sucesso_limpa_requerentes(
        self, mock_get, mock_tok, mock_del, mock_status_db, mock_msg_req
    ):
        mock_get.side_effect = [
            _fake_response(200, {"status": 5, "is_deleted": 0}),
            _fake_response(200, [{"type": 1, "users_id": 77}]),
        ]

        res = glpi_monitor.verificar_status_chamado(58)

        self.assertEqual(res, 5)
        mock_msg_req.assert_called_once_with(58, 77, 5, None)
        mock_del.assert_has_calls([
            call(58, "chamados_notificados"),
            call(58, "notificacoes_requerentes"),
        ])

    @patch.object(glpi_monitor, "registrar_notificacao")
    @patch.object(glpi_monitor, "enviar_mensagem_whatsapp", return_value=True)
    def test_mensagem_para_tecnico_telefones(self, mock_envio, mock_reg):
        chamado = {
            "id_chamado": 200,
            "setor": "TI",
            "titulo": "Impressora",
            "dados_requerente": {"nome": "Ana"},
        }
        for vazio in (None, "", "   "):
            with self.subTest(telefone=vazio):
                tec = {"id": 1, "nome": "Carlos", "telefone": vazio}
                self.assertFalse(glpi_monitor.mensagem_para_tecnico(chamado, tec))
        mock_envio.assert_not_called()

        tec_ok = {"id": 1, "nome": "Carlos", "telefone": "92999999999"}
        self.assertTrue(glpi_monitor.mensagem_para_tecnico(chamado, tec_ok))
        mock_envio.assert_called_once()
        mock_reg.assert_called_once_with(200, 1)

    @patch.object(glpi_monitor, "buscar_usuario", return_value={"id": 1, "nome": "Ana"})
    def test_processar_chamados_brutos_sem_setor(self, mock_user):
        brutos = [{"2": 300, "1": "Teste", "12": 1, "4": 10, "5": None, "83": None}]
        limpos = glpi_monitor.processar_chamados_brutos(brutos)

        self.assertEqual(len(limpos), 1)
        self.assertEqual(limpos[0]["setor"], "Não informado")

    @patch.object(glpi_monitor, "GLPI_API_URL", "http://glpi.local/apirest.php")
    @patch.object(glpi_monitor, "obter_token_cache", return_value="tok")
    @patch("glpi_monitor.requests.get")
    def test_buscar_usuario_campos_none(self, mock_get, mock_tok):
        mock_get.return_value = _fake_response(
            200,
            {"id": 9, "name": "jdoe", "mobile": "", "firstname": None, "realname": "Silva", "location": None},
        )
        u1 = glpi_monitor.buscar_usuario(9)
        self.assertEqual(u1["nome"], "Silva")

        mock_get.return_value = _fake_response(
            200,
            {"id": 9, "name": "jdoe", "mobile": "", "firstname": None, "realname": None, "location": None},
        )
        u2 = glpi_monitor.buscar_usuario(9)
        self.assertEqual(u2["nome"], "jdoe")
        self.assertEqual(mock_get.call_args.kwargs["timeout"], glpi_monitor.HTTP_TIMEOUT)


if __name__ == "__main__":
    unittest.main()
