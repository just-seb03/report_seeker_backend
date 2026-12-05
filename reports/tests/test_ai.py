"""Pruebas unitarias para la configuración, servicio de análisis IA y SSE."""

import io
import json
import tempfile
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from reports import ai_config
from reports.models import Reporte, Usuario
from reports.services.ai_service import (
    analizar_imagen_con_ia,
    desuscribir_eventos_ia,
    procesar_analisis_reporte,
    suscribir_eventos_ia,
)


def _crear_imagen_prueba() -> bytes:
    buf = io.BytesIO()
    img = Image.new('RGB', (1200, 900), color=(200, 80, 40))
    img.save(buf, format='JPEG')
    return buf.getvalue()


class AIIntegrationTests(TestCase):
    def setUp(self):
        self.media_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_dir.cleanup)

        self.usuario = Usuario.objects.create(
            usuario_id=10482,
            nombre='Operario Test',
            correo='operario.ai@example.com',
            cargo='Prevencionista',
            pin='1234',
        )
        self.auth_user = User.objects.create_user(username='10482', password='x')
        self.client = APIClient()
        self.client.force_authenticate(user=self.auth_user)

    def test_ai_config_exposes_model_name(self):
        self.assertIsInstance(ai_config.MODEL_NAME, str)
        self.assertTrue(len(ai_config.MODEL_NAME.strip()) > 0)

    def test_analizar_imagen_usa_model_name_de_ai_config(self):
        with override_settings(MEDIA_ROOT=self.media_dir.name):
            foto = SimpleUploadedFile('test.jpg', _crear_imagen_prueba(), content_type='image/jpeg')
            reporte = Reporte.objects.create(
                titulo='Fuga menor',
                fecha_captura=timezone.now(),
                usuario=self.usuario,
                fotografia=foto,
            )

            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps({'message': {'content': 'Se observa derrame en piso.'}}).encode('utf-8')
            mock_resp.__enter__.return_value = mock_resp

            with patch('reports.services.ai_service.urllib.request.urlopen', return_value=mock_resp) as mock_urlopen:
                texto = analizar_imagen_con_ia(reporte.fotografia.path, pregunta='¿Qué ves?')

            self.assertEqual(texto, 'Se observa derrame en piso.')
            req = mock_urlopen.call_args[0][0]
            enviado = json.loads(req.data.decode('utf-8'))
            self.assertEqual(enviado['model'], ai_config.MODEL_NAME)
            self.assertEqual(enviado['messages'][0]['content'], '¿Qué ves?')
            self.assertEqual(len(enviado['messages'][0]['images']), 1)

    def test_procesar_analisis_reporte_persiste_y_emite_sse(self):
        with override_settings(MEDIA_ROOT=self.media_dir.name):
            foto = SimpleUploadedFile('casco.jpg', _crear_imagen_prueba(), content_type='image/jpeg')
            reporte = Reporte.objects.create(
                titulo='Sin casco',
                fecha_captura=timezone.now(),
                usuario=self.usuario,
                fotografia=foto,
            )

            q = suscribir_eventos_ia()
            try:
                with patch('reports.services.ai_service.analizar_imagen_con_ia', return_value='Operario sin casco.'):
                    procesar_analisis_reporte(reporte.id)

                reporte.refresh_from_db()
                self.assertEqual(reporte.analisis_estado, 'completado')
                self.assertEqual(reporte.analisis_ia, 'Operario sin casco.')

                evento = q.get_nowait()
                self.assertEqual(evento['reporte_id'], reporte.id)
                self.assertEqual(evento['analisis_estado'], 'completado')
                self.assertEqual(evento['modelo'], ai_config.MODEL_NAME)
            finally:
                desuscribir_eventos_ia(q)

    def test_endpoint_analizar_sync_y_sse_connected(self):
        with override_settings(MEDIA_ROOT=self.media_dir.name):
            foto = SimpleUploadedFile('cable.jpg', _crear_imagen_prueba(), content_type='image/jpeg')
            reporte = Reporte.objects.create(
                titulo='Cable expuesto',
                fecha_captura=timezone.now(),
                usuario=self.usuario,
                fotografia=foto,
            )

            with patch('reports.views.ai_views.analizar_imagen_con_ia', return_value='Cable sin aislación.'):
                resp = self.client.post(
                    '/api/v1/ai/analizar/',
                    {'reporte_id': reporte.id, 'pregunta': 'Evalúa riesgo', 'sync': True},
                    format='json',
                )

            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.data['analisis_ia'], 'Cable sin aislación.')
            self.assertEqual(resp.data['modelo'], ai_config.MODEL_NAME)

            sse_resp = self.client.get('/api/v1/ai/events/')
            self.assertEqual(sse_resp.status_code, 200)
            self.assertTrue(sse_resp['Content-Type'].startswith('text/event-stream'))
            primer_chunk = next(sse_resp.streaming_content).decode('utf-8')
            self.assertIn('event: connected', primer_chunk)
            self.assertIn(ai_config.MODEL_NAME, primer_chunk)
            sse_resp.close()
