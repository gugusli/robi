import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch, MagicMock
from ai import llamar_llm


class TestAI:
    def test_sin_api_key_lanza_error(self):
        import ai
        ai._llaves = []
        with patch.dict(os.environ, {}, clear=True):
            try:
                llamar_llm("prompt")
                assert False, "Debió lanzar ValueError"
            except ValueError as e:
                assert "OPENROUTER_API_KEY" in str(e)

    @patch("ai.requests.post")
    def test_llamada_exitosa_retorna_contenido(self, mock_post):
        import ai
        ai._llaves = []
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": " Hola mundo "}}]
        }
        mock_post.return_value = mock_resp
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-test"}):
            resultado = llamar_llm("system prompt")
        assert resultado == "Hola mundo"
        mock_post.assert_called_once()

    @patch("ai.requests.post")
    def test_error_api_retorna_mensaje_fallback(self, mock_post):
        import ai
        ai._llaves = []
        mock_post.side_effect = Exception("timeout")
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-test"}):
            resultado = llamar_llm("prompt")
        assert resultado == ""

    @patch("ai.requests.post")
    def test_rotacion_cuando_primera_key_falla(self, mock_post):
        import ai
        ai._llaves = []
        ai._indice_actual = 0
        resp_ok = MagicMock()
        resp_ok.json.return_value = {
            "choices": [{"message": {"content": "segunda key funciona"}}]
        }
        mock_post.side_effect = [Exception("timeout"), resp_ok]
        with patch.dict(os.environ, {
            "OPENROUTER_API_KEY": "sk-fallo",
            "OPENROUTER_API_KEY_2": "sk-funciona",
        }):
            resultado = llamar_llm("prompt")
        assert resultado == "segunda key funciona"
        assert ai._indice_actual == 1
