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
