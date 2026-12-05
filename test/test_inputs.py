"""
Suite de Pruebas de Input (Validación de Entradas y Casos Límite).

Verifica cómo los serializadores, campos personalizados y endpoints procesan
entradas vacías, tipos incorrectos, formatos inválidos, valores límite y
cadenas potencialmente peligrosas.
"""

import base64
import io
import uuid
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from PIL import Image
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from reports.models import Localizacion, Reporte, Usuario
from reports.serializers.common import Base64ImageField, MAX_BASE64_PAYLOAD_BYTES


class InputValidationTests(TestCase):
    """Pruebas de validación de entradas y fronteras de datos."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.usuario = Usuario.objects.create(
            usuario_id=10482,
            nombre='Sebastián Arredondo',
            correo='sebastian@minera.cl',
            cargo='Prevencionista de Riesgos',
            pin='1234',
            estado='activo',
        )
        self.django_user = User.objects.create_user(
            username=str(self.usuario.usuario_id),
            email=self.usuario.correo,
            password='pin',
        )
        self.staff_user = User.objects.create_user(
            username='admin_inputs',
            email='admin@minera.cl',
            password='admin',
            is_staff=True,
        )
        self.localizacion = Localizacion.objects.create(
            id=1,
            nombre='Nivel Central - Túnel 4',
            activo=True,
        )

    def tearDown(self):
        cache.clear()

    # [INPUT] Verifica que el login rechace payloads sin usuario_id o sin pin.
    def test_login_missing_fields_rejected(self):
        """Rechaza solicitudes de login con campos obligatorios ausentes o vacíos."""
        for payload in [{}, {'usuario_id': 10482}, {'pin': '1234'}, {'usuario_id': '', 'pin': ''}]:
            res = self.client.post('/api/v1/auth/login/', payload, format='json')
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    # [INPUT] Verifica que verify-worker valide el rango numérico de 5 dígitos y formato de email.
    def test_verify_worker_invalid_id_range_and_email_format(self):
        """Rechaza usuario_id fuera de 5 dígitos o correo con formato inválido."""
        res_short = self.client.post(
            '/api/v1/auth/verify-worker/',
            {'usuario_id': 999, 'correo': 'sebastian@minera.cl'},
            format='json',
        )
        self.assertEqual(res_short.status_code, status.HTTP_400_BAD_REQUEST)

        res_email = self.client.post(
            '/api/v1/auth/verify-worker/',
            {'usuario_id': 10482, 'correo': 'no-es-correo'},
            format='json',
        )
        self.assertEqual(res_email.status_code, status.HTTP_400_BAD_REQUEST)

    # [INPUT] Verifica que pin-recovery exija exactamente 4 dígitos numéricos para el nuevo PIN.
    def test_pin_recovery_rejects_non_4_digit_numeric_pin(self):
        """Rechaza PINs con letras, menor longitud o mayor longitud a 4 dígitos."""
        self.client.force_authenticate(user=self.staff_user)
        for bad_pin in ['abcd', '123', '12345', '12a4', '']:
            res = self.client.post(
                '/api/v1/auth/pin-recovery/',
                {'usuario_id': 10482, 'nuevo_pin': bad_pin},
                format='json',
            )
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    # [INPUT] Verifica que change-email rechace correos ya asignados a otro trabajador.
    def test_change_email_rejects_duplicate_email_from_other_user(self):
        """Impide asignar un correo corporativo que ya pertenece a otro usuario."""
        self.client.force_authenticate(user=self.django_user)
        Usuario.objects.create(
            usuario_id=48291,
            nombre='Carlos Mendoza',
            correo='carlos@minera.cl',
            cargo='Supervisor',
            pin='4321',
            estado='activo',
        )
        res = self.client.post(
            '/api/v1/auth/change-email/',
            {'usuario_id': 10482, 'pin': '1234', 'nuevo_correo': 'CARLOS@MINERA.CL'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    # [INPUT] Verifica que Base64ImageField acepte None o cadena vacía retornando None.
    def test_base64_image_field_accepts_empty_values(self):
        """Retorna None cuando no se adjunta fotografía."""
        field = Base64ImageField()
        self.assertIsNone(field.to_internal_value(None))
        self.assertIsNone(field.to_internal_value(''))

    # [INPUT] Verifica que Base64ImageField rechace tipos distintos de str (lista, dict, int).
    def test_base64_image_field_rejects_non_string_types(self):
        """Rechaza entradas no textuales en Base64ImageField."""
        field = Base64ImageField()
        for bad_input in [12345, ['a'], {'data': 'abc'}]:
            with self.assertRaises(ValidationError):
                field.to_internal_value(bad_input)

    # [INPUT] Verifica que Base64ImageField acepte imágenes reales válidas PNG y JPEG.
    def test_base64_image_field_accepts_valid_png_and_jpeg_magic_bytes(self):
        """Decodifica correctamente imágenes reales válidas PNG y JPEG."""
        field = Base64ImageField()
        png_buf = io.BytesIO()
        Image.new('RGB', (2, 2), color='red').save(png_buf, format='PNG')
        jpg_buf = io.BytesIO()
        Image.new('RGB', (2, 2), color='blue').save(jpg_buf, format='JPEG')

        png_b64 = base64.b64encode(png_buf.getvalue()).decode('ascii')
        jpg_b64 = base64.b64encode(jpg_buf.getvalue()).decode('ascii')

        png_file = field.to_internal_value(png_b64)
        jpg_file = field.to_internal_value(jpg_b64)

        self.assertTrue(png_file.name.endswith('.png'))
        self.assertTrue(jpg_file.name.endswith('.jpg'))

    # [INPUT] Verifica que Base64ImageField rechace scripts o archivos disfrazados sin firma de imagen.
    def test_base64_image_field_rejects_disguised_script_payload(self):
        """Rechaza payloads no-imagen (scripts/texto) tras eliminar el fallback permisivo."""
        field = Base64ImageField()
        fake_b64 = base64.b64encode(b'#!/bin/bash\nrm -rf /\n').decode('ascii')
        with self.assertRaises(ValidationError):
            field.to_internal_value(fake_b64)

    # [INPUT] Verifica que Base64ImageField rechace cadenas Base64 corruptas o mal formadas.
    def test_base64_image_field_rejects_corrupt_base64_payload(self):
        """Rechaza cadenas Base64 corruptas que no pasan la decodificación estricta."""
        field = Base64ImageField()
        for bad_b64 in ['!!!no-es-base64!!!', 'data:image/png;base64,@@@invalido@@@']:
            with self.assertRaises(ValidationError):
                field.to_internal_value(bad_b64)

    # [INPUT] Verifica que Base64ImageField rechace payloads mayores a 10 MB antes de decodificar.
    def test_base64_image_field_rejects_payload_exceeding_10mb(self):
        """Bloquea cadenas Base64 que superan MAX_BASE64_PAYLOAD_BYTES."""
        field = Base64ImageField()
        oversized = 'A' * (MAX_BASE64_PAYLOAD_BYTES + 1)
        with self.assertRaises(ValidationError):
            field.to_internal_value(oversized)

    # [INPUT] Verifica que ReporteViewSet rechace prioridad o estado fuera de los valores permitidos.
    def test_reporte_create_rejects_invalid_prioridad_and_estado(self):
        """Rechaza opciones inválidas en prioridad y estado al crear un reporte."""
        self.client.force_authenticate(user=self.django_user)
        payload = {
            'titulo': 'Prueba opciones inválidas',
            'fecha_captura': timezone.now().isoformat(),
            'prioridad': 'CriticaExtrema',
            'estado': 'archivado_inexistente',
        }
        res = self.client.post('/api/v1/reportes/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('prioridad', res.data)
        self.assertIn('estado', res.data)

    # [INPUT] Verifica que ReporteViewSet rechace título vacío o ausente.
    def test_reporte_create_rejects_blank_titulo(self):
        """Rechaza la creación de reportes sin título."""
        self.client.force_authenticate(user=self.django_user)
        payload = {
            'titulo': '   ',
            'fecha_captura': timezone.now().isoformat(),
            'prioridad': 'Media',
            'estado': 'capturado',
        }
        res = self.client.post('/api/v1/reportes/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    # [INPUT] Verifica que cadenas con sintaxis SQLi o XSS se almacenen de forma segura sin romper el ORM.
    def test_reporte_create_handles_special_chars_and_sqli_like_strings_safely(self):
        """Almacena texto con comillas/SQL/HTML sin provocar errores de base de datos."""
        self.client.force_authenticate(user=self.django_user)
        malicious_text = "'; DROP TABLE reports_reporte; -- <script>alert(1)</script>"
        payload = {
            'titulo': malicious_text[:100],
            'descripcion': malicious_text,
            'fecha_captura': timezone.now().isoformat(),
            'prioridad': 'Alta',
            'estado': 'capturado',
            'localizacion': self.localizacion.id,
        }
        res = self.client.post('/api/v1/reportes/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Reporte.objects.count(), 1)

    # [INPUT] Verifica que SyncPushView rechace UUID malformado o tipos inválidos en el lote.
    def test_sync_push_rejects_malformed_uuid_and_invalid_types(self):
        """Rechaza lotes en /api/v1/sync/push/ con UUID inválido o estructura errónea."""
        self.client.force_authenticate(user=self.django_user)
        res_uuid = self.client.post(
            '/api/v1/sync/push/',
            {
                'reportes': [{
                    'uuid': 'no-es-un-uuid',
                    'titulo': 'Falla',
                    'fecha_captura': timezone.now().isoformat(),
                    'prioridad': 'Alta',
                    'estado': 'capturado',
                    'usuario_id': self.usuario.usuario_id,
                }],
                'historial': [],
            },
            format='json',
        )
        self.assertEqual(res_uuid.status_code, status.HTTP_400_BAD_REQUEST)

        res_not_list = self.client.post(
            '/api/v1/sync/push/',
            {'reportes': 'esto-no-es-una-lista', 'historial': []},
            format='json',
        )
        self.assertEqual(res_not_list.status_code, status.HTTP_400_BAD_REQUEST)

    # [INPUT] Verifica que SyncPushView acepte un lote vacío válido sin fallar.
    def test_sync_push_accepts_empty_lists(self):
        """Procesa correctamente un push con listas vacías de reportes e historial."""
        self.client.force_authenticate(user=self.django_user)
        res = self.client.post('/api/v1/sync/push/', {'reportes': [], 'historial': []}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(uuid.UUID(int=0).version, None)  # sanity check sin efectos
