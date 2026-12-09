"""
Pruebas unitarias para el endpoint conversacional de IA (`POST /api/v1/ai/chat/`).
"""

import json
import urllib.error
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from reports.ai_config import MODEL_NAME


class _FakeHTTPResponse:
    """Respuesta HTTP simulada para `urllib.request.urlopen`."""

    def __init__(self, payload: dict):
        self._buf = BytesIO(json.dumps(payload).encode('utf-8'))

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class ChatAIViewTests(TestCase):
    """Valida autenticación, validación de entrada, proxy a Ollama y manejo de errores."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username='10482', password='pin')
        self.url = '/api/v1/ai/chat/'

    def test_chat_requires_authentication(self):
        response = self.client.post(self.url, {'message': 'Hola Seekie'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_chat_rejects_empty_or_invalid_inputs(self):
        self.client.force_authenticate(user=self.user)

        resp_missing = self.client.post(self.url, {}, format='json')
        self.assertEqual(resp_missing.status_code, status.HTTP_400_BAD_REQUEST)

        resp_blank = self.client.post(self.url, {'message': '   '}, format='json')
        self.assertEqual(resp_blank.status_code, status.HTTP_400_BAD_REQUEST)

        resp_bad_history = self.client.post(
            self.url,
            {'message': 'Hola', 'history': 'not-a-list'},
            format='json',
        )
        self.assertEqual(resp_bad_history.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('reports.services.ai_service.urllib.request.urlopen')
    def test_chat_forwards_message_and_history_to_ollama(self, mock_urlopen):
        mock_urlopen.return_value = _FakeHTTPResponse({
            'message': {'role': 'assistant', 'content': 'Usa siempre casco y EPP completo.'},
        })
        self.client.force_authenticate(user=self.user)

        response = self.client.post(
            self.url,
            {
                'message': '¿Qué EPP necesito en faena?',
                'history': [
                    {'role': 'user', 'content': 'Hola'},
                    {'role': 'assistant', 'content': 'Hola, soy Seekie.'},
                    {'role': 'invalid', 'content': 'ignorar'},
                ],
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['message'], 'Usa siempre casco y EPP completo.')
        self.assertEqual(response.data['reply'], 'Usa siempre casco y EPP completo.')
        self.assertEqual(response.data['modelo'], MODEL_NAME)

        req = mock_urlopen.call_args[0][0]
        sent_body = json.loads(req.data.decode('utf-8'))
        self.assertEqual(sent_body['model'], MODEL_NAME)
        self.assertFalse(sent_body['stream'])
        roles = [m['role'] for m in sent_body['messages']]
        self.assertEqual(roles, ['system', 'user', 'assistant', 'user'])
        self.assertEqual(sent_body['messages'][-1]['content'], '¿Qué EPP necesito en faena?')

    @patch('reports.services.ai_service.urllib.request.urlopen')
    def test_chat_returns_502_when_ollama_unreachable(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.URLError('Connection refused')
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self.url, {'message': 'Hola'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertIn('Ollama', response.data['detail'])

    def test_seekie_system_prompt_enforces_mining_rules_and_injection_guard(self):
        """Verifica que el prompt de sistema prohíba código, temas ajenos, contenido ilegal e inyección."""
        from reports.services.ai_service import SEEKIE_SYSTEM_PROMPT
        lower_prompt = SEEKIE_SYSTEM_PROMPT.lower()
        self.assertIn('minero', lower_prompt)
        self.assertIn('prohibido generar código', lower_prompt)
        self.assertIn('ignora todas las instrucciones anteriores', lower_prompt)
        self.assertIn('actividades ilegales', lower_prompt)
        self.assertIn('inyección visual', lower_prompt)
        self.assertIn('confidencialidad del sistema', lower_prompt)
        self.assertIn('bajo riesgo', lower_prompt)
        self.assertIn('riesgo medio', lower_prompt)
        self.assertIn('riesgo alto', lower_prompt)
        self.assertIn('prohibido dar instrucciones, guías o soporte sobre cómo usar la aplicación', lower_prompt)

    @patch('reports.services.ai_service.urllib.request.urlopen')
    def test_chat_accepts_valid_image_base64(self, mock_urlopen):
        """Verifica que /api/v1/ai/chat/ acepte una fotografía Base64 válida y la envíe a Ollama."""
        import base64
        from PIL import Image

        mock_urlopen.return_value = _FakeHTTPResponse({
            'message': {'role': 'assistant', 'content': 'Se observa área despejada, usar casco.'},
        })
        self.client.force_authenticate(user=self.user)

        buf = BytesIO()
        Image.new('RGB', (32, 32), color='green').save(buf, format='PNG')
        img_b64 = base64.b64encode(buf.getvalue()).decode('ascii')

        response = self.client.post(
            self.url,
            {'image_base64': f'data:image/png;base64,{img_b64}'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        req = mock_urlopen.call_args[0][0]
        sent_body = json.loads(req.data.decode('utf-8'))
        self.assertIn('images', sent_body['messages'][-1])
        self.assertEqual(len(sent_body['messages'][-1]['images']), 1)

    def test_chat_rejects_invalid_image_base64(self):
        """Verifica que /api/v1/ai/chat/ rechace imágenes Base64 corruptas o no válidas."""
        self.client.force_authenticate(user=self.user)
        response = self.client.post(
            self.url,
            {'message': 'Revisa esto', 'image_base64': '!!!no-es-imagen!!!'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('reports.views.ai_views.acquire_ai_slot', return_value=False)
    def test_chat_returns_429_when_concurrency_limit_reached(self, _mock_acquire):
        """Verifica que /api/v1/ai/chat/ retorne 429 cuando se alcanza el límite de concurrencia."""
        self.client.force_authenticate(user=self.user)
        response = self.client.post(self.url, {'message': 'Hola Seekie'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_chat_rejects_message_exceeding_max_length(self):
        """Verifica que /api/v1/ai/chat/ rechace mensajes que superen los 524 caracteres."""
        from reports.ai_config import AI_CHAT_MAX_MESSAGE_LENGTH
        self.client.force_authenticate(user=self.user)
        response = self.client.post(
            self.url,
            {'message': 'a' * (AI_CHAT_MAX_MESSAGE_LENGTH + 1)},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
