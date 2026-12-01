import os
import unittest
from unittest.mock import Mock, patch

import requests
from services import llm_service


def response(data):
    result = Mock()
    result.json.return_value = data
    return result


def response_sse(contenido):
    """Simula la respuesta en streaming (SSE) de la API de NVIDIA."""
    import json

    result = Mock()
    eventos = [
        {"choices": [{"delta": {"reasoning_content": "pensando"}}]},
        {"choices": [{"delta": {"content": contenido}}]},
    ]
    result.iter_lines.return_value = [
        ("data: " + json.dumps(evento)).encode("utf-8") for evento in eventos
    ] + [b"data: [DONE]"]
    return result


class LLMFallbackTests(unittest.TestCase):
    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "gemini-2.5-flash", "NVIDIA_API_KEY": ""})
    @patch.object(llm_service.requests, "post")
    def test_gemini_success_does_not_call_ollama(self, post):
        post.return_value = response({"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"asunto":"Prueba"}'}]}}]})
        self.assertEqual(llm_service.extraer_json_con_llm("texto"), {"asunto": "Prueba"})
        self.assertEqual(post.call_count, 1)
        self.assertIn("generativelanguage.googleapis.com", post.call_args.args[0])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "gemini-2.5-flash", "NVIDIA_API_KEY": ""})
    @patch.object(llm_service.requests, "post")
    def test_both_document_types_fall_back_to_ollama(self, post):
        for extract in [llm_service.extraer_json_con_llm, llm_service.extraer_json_con_llm_resolucion]:
            with self.subTest(extract=extract.__name__):
                post.reset_mock()
                post.side_effect = [requests.ConnectionError(), response({"response": '{"campo":"valor"}'})]
                self.assertEqual(extract("texto OCR"), {"campo": "valor"})
                args, kwargs = post.call_args
                self.assertIn("/api/generate", args[0])
                self.assertIn("texto OCR", kwargs["json"]["prompt"])
                self.assertIn("gemini-2.5-flash:generateContent", post.call_args_list[0].args[0])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "", "NVIDIA_API_KEY": ""})
    @patch.object(llm_service.requests, "post", side_effect=requests.ConnectionError())
    def test_no_key_tries_ollama(self, post):
        self.assertIsNone(llm_service.extraer_json_con_llm("texto"))
        self.assertEqual(post.call_count, 1)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "NVIDIA_API_KEY": ""})
    @patch.object(llm_service.requests, "post")
    def test_blocked_gemini_and_invalid_ollama_return_none(self, post):
        post.side_effect = [response({"candidates": [{"finishReason": "SAFETY"}]}), response({"response": "[]"})]
        self.assertIsNone(llm_service.extraer_json_con_llm("texto"))
        self.assertEqual(post.call_count, 2)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "NVIDIA_API_KEY": ""})
    @patch.object(llm_service.requests, "post", side_effect=requests.Timeout())
    def test_both_providers_fail_without_crashing(self, post):
        self.assertIsNone(llm_service.extraer_json_con_llm_resolucion("texto"))
        self.assertEqual(post.call_count, 2)

    @patch.dict(os.environ, {"NVIDIA_API_KEY": "nv-test", "NVIDIA_REASONING_EFFORT": "",
                             "GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "gemini-2.5-flash"})
    @patch.object(llm_service.requests, "post")
    def test_nvidia_has_priority_and_skips_other_providers(self, post):
        post.return_value = response_sse('{"campo":"valor"}')
        self.assertEqual(llm_service.extraer_json_con_llm("texto OCR"), {"campo": "valor"})
        self.assertEqual(post.call_count, 1)
        args, kwargs = post.call_args
        self.assertIn("integrate.api.nvidia.com", args[0])
        self.assertIn("Bearer nv-test", kwargs["headers"]["Authorization"])
        self.assertIn("texto OCR", kwargs["json"]["messages"][0]["content"])
        self.assertTrue(kwargs["json"]["stream"])
        self.assertTrue(kwargs["stream"])

    @patch.dict(os.environ, {"NVIDIA_API_KEY": "nv-test", "GEMINI_API_KEY": "", "NVIDIA_REASONING_EFFORT": ""})
    @patch.object(llm_service.requests, "post")
    def test_nvidia_failure_falls_back_to_ollama(self, post):
        post.side_effect = [requests.ConnectionError(), response({"response": '{"campo":"valor"}'})]
        self.assertEqual(llm_service.extraer_json_con_llm("texto"), {"campo": "valor"})
        self.assertIn("/api/generate", post.call_args.args[0])

    @patch.dict(os.environ, {"NVIDIA_REASONING_EFFORT": ""})
    @patch.object(llm_service, "_post_nvidia")
    def test_nvidia_retries_once_on_invalid_json(self, post_nvidia):
        def sse(contenido):
            import json

            result = Mock()
            result.status_code = 200
            result.iter_lines.return_value = [
                ("data: " + json.dumps({"choices": [{"delta": {"content": contenido}}]})).encode(),
                b"data: [DONE]",
            ]
            return result

        # Primero truncado (como si se hubiera agotado max_tokens), luego valido.
        post_nvidia.side_effect = [sse('{"campo": "val'), sse('{"campo":"valor"}')]
        self.assertEqual(llm_service._nvidia_generar("texto", 100, "key"), {"campo": "valor"})
        self.assertEqual(post_nvidia.call_count, 2)

    @patch.object(llm_service, "_extraer_con_proveedores", return_value={"ok": True})
    def test_resolution_uses_large_token_budget(self, proveedores):
        llm_service.extraer_json_con_llm_resolucion("texto")
        self.assertEqual(proveedores.call_args.kwargs.get("max_output_tokens"), 16384)

    @patch.dict(os.environ, {"NVIDIA_API_KEY": "nv", "GEMINI_API_KEY": "g",
                             "GEMINI_MODEL": "gemini-3.6-flash", "NVIDIA_REASONING_EFFORT": ""})
    @patch.object(llm_service, "_nvidia_generar",
                  return_value={"nro_resolucion": None, "considerandos": [], "articulos": []})
    @patch.object(llm_service.requests, "post")
    def test_all_null_nvidia_falls_back_to_gemini_when_content_required(self, post, nvidia):
        post.return_value = response({"candidates": [{"finishReason": "STOP",
                                                       "content": {"parts": [{"text": '{"nro_resolucion":"001-2024"}'}]}}]})
        result = llm_service.extraer_json_con_llm_resolucion("texto")
        self.assertEqual(result["nro_resolucion"], "001-2024")
        self.assertEqual(post.call_count, 1)  # solo Gemini

    @patch.dict(os.environ, {"NVIDIA_API_KEY": "nv", "GEMINI_API_KEY": "", "NVIDIA_REASONING_EFFORT": ""})
    @patch.object(llm_service, "_nvidia_generar",
                  return_value={"campo": None, "otro": []})
    def test_all_null_nvidia_allowed_when_content_not_required(self, nvidia):
        # ruta de plantillas: no exigir contenido, no caer a otros proveedores
        result = llm_service._extraer_con_proveedores("texto", max_output_tokens=4096)
        self.assertEqual(result, {"campo": None, "otro": []})


if __name__ == "__main__":
    unittest.main()