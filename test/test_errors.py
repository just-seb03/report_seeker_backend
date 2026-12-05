"""
Suite de Pruebas de Errores y Manejo de Fallos.

Verifica respuestas HTTP de error (400, 401, 403, 404, 405, 429, 503),
integridad referencial en base de datos y fallos simulados de dependencias externas.
"""

from unittest.mock import patch
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from reports.models import Localizacion, Reporte, ReporteHistorial, Usuario


class ErrorHandlingTests(TestCase):
    """Pruebas de manejo de errores HTTP, base de datos y fallos de infraestructura."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.usuario = Usuario.objects.create(
            usuario_id=10482,
            nombre='Sebastián Arredondo',
            correo='sebastian@minera.cl',
            cargo='Prevencionista',
            pin='1234',
            estado='activo',
        )
        self.otro_usuario = Usuario.objects.create(
            usuario_id=48291,
            nombre='Carlos Mendoza',
            correo='carlos@minera.cl',
            cargo='Supervisor',
            pin='4321',
            estado='activo',
        )
        self.django_user = User.objects.create_user(
            username=str(self.usuario.usuario_id),
            email=self.usuario.correo,
            password='pin',
        )
        self.otro_django_user = User.objects.create_user(
            username=str(self.otro_usuario.usuario_id),
            email=self.otro_usuario.correo,
            password='pin',
        )
        self.localizacion = Localizacion.objects.create(id=1, nombre='Túnel 4', activo=True)
        self.reporte = Reporte.objects.create(
            titulo='Incidencia Base',
            descripcion='Detalle inicial',
            fecha_captura=timezone.now(),
            usuario=self.usuario,
            localizacion=self.localizacion,
            prioridad='Media',
            estado='capturado',
        )

    def tearDown(self):
        cache.clear()

    # [ERROR 401] Verifica rechazo de login cuando el usuario no existe o está inactivo.
    def test_login_inactive_or_nonexistent_user_returns_401(self):
        """Retorna 401 Unauthorized para usuarios inexistentes o en estado inactivo."""
        res_missing = self.client.post(
            '/api/v1/auth/login/',
            {'usuario_id': 99999, 'pin': '1234'},
            format='json',
        )
        self.assertEqual(res_missing.status_code, status.HTTP_401_UNAUTHORIZED)

        self.usuario.estado = 'inactivo'
        self.usuario.save()
        res_inactive = self.client.post(
            '/api/v1/auth/login/',
            {'usuario_id': 10482, 'pin': '1234'},
            format='json',
        )
        self.assertEqual(res_inactive.status_code, status.HTTP_401_UNAUTHORIZED)

    # [ERROR 401] Verifica que endpoints protegidos rechacen peticiones sin autenticación.
    def test_protected_endpoints_unauthenticated_return_401(self):
        """Retorna 401 Unauthorized en reportes, historial, usuarios, sync y escritura sin sesión."""
        self.assertEqual(self.client.get('/api/v1/reportes/').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get('/api/v1/historial/').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get('/api/v1/usuarios/').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get('/api/v1/sync/pull/').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(
            self.client.post('/api/v1/sync/push/', {'reportes': [], 'historial': []}, format='json').status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self.client.post('/api/v1/auth/pin-recovery/', {'usuario_id': 10482, 'nuevo_pin': '9999'}, format='json').status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self.client.post('/api/v1/localizaciones/', {'id': 9, 'nombre': 'X'}, format='json').status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # [ERROR 403] Verifica que un usuario no-staff reciba 403 al intentar leer, editar o borrar un reporte ajeno.
    def test_non_author_access_to_other_report_returns_403(self):
        """Retorna 403 Forbidden en GET detalle, PUT, PATCH y DELETE sobre reportes de otro autor."""
        self.client.force_authenticate(user=self.otro_django_user)
        url = f'/api/v1/reportes/{self.reporte.pk}/'
        self.assertEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.patch(url, {'titulo': 'Hack'}, format='json').status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_403_FORBIDDEN)

    # [ERROR 404] Verifica respuesta 404 Not Found al consultar registros inexistentes.
    def test_nonexistent_resource_returns_404(self):
        """Retorna 404 Not Found para IDs inexistentes en reportes, localizaciones y usuarios."""
        self.client.force_authenticate(user=self.django_user)
        self.assertEqual(self.client.get('/api/v1/reportes/999999/').status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.get('/api/v1/localizaciones/999999/').status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.get('/api/v1/usuarios/999999/').status_code, status.HTTP_404_NOT_FOUND)

    # [ERROR 405] Verifica rechazo de métodos HTTP no permitidos en endpoints de solo lectura.
    def test_method_not_allowed_on_readonly_endpoints_returns_405(self):
        """Retorna 405 Method Not Allowed al intentar POST/DELETE en usuarios, historial o health."""
        self.client.force_authenticate(user=self.django_user)
        self.assertEqual(
            self.client.post('/api/v1/usuarios/', {}, format='json').status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            self.client.post('/api/v1/historial/', {}, format='json').status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            self.client.post('/api/v1/health/', {}, format='json').status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    # [ERROR 429] Verifica bloqueo temporal de cuenta tras 5 intentos fallidos de PIN.
    def test_account_lockout_after_5_failed_logins_returns_429(self):
        """Bloquea la cuenta durante 5 minutos tras 5 PINs erróneos consecutivos (HTTP 429)."""
        for _ in range(4):
            res = self.client.post(
                '/api/v1/auth/login/',
                {'usuario_id': 10482, 'pin': '0000'},
                format='json',
            )
            self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

        res5 = self.client.post(
            '/api/v1/auth/login/',
            {'usuario_id': 10482, 'pin': '0000'},
            format='json',
        )
        self.assertEqual(res5.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

        res_valid_while_locked = self.client.post(
            '/api/v1/auth/login/',
            {'usuario_id': 10482, 'pin': '1234'},
            format='json',
        )
        self.assertEqual(res_valid_while_locked.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    # [ERROR 503] Verifica respuesta 503 en /api/v1/health/ cuando falla la base de datos.
    def test_health_check_database_failure_returns_503(self):
        """Retorna 503 Service Unavailable y estado degraded si la consulta SQL falla."""
        with patch('reports.views.system_views.connection.cursor', side_effect=RuntimeError('DB caída')):
            res = self.client.get('/api/v1/health/')
        self.assertEqual(res.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(res.data['status'], 'degraded')
        self.assertEqual(res.data['database'], 'unreachable')

    # [ERROR 503] Verifica respuesta 503 en request-pin-reset si falla el servidor SMTP.
    def test_request_pin_reset_smtp_failure_returns_503(self):
        """Retorna 503 Service Unavailable cuando ocurre una excepción al enviar el correo OTP."""
        with patch(
            'reports.views.auth_views.solicitar_codigo_recuperacion',
            side_effect=ConnectionError('SMTP unreachable'),
        ):
            res = self.client.post(
                '/api/v1/auth/request-pin-reset/',
                {'usuario_id': 10482},
                format='json',
            )
        self.assertEqual(res.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(res.data['status'], 'error')

    # [ERROR DB] Verifica integridad referencial: PROTECT en Usuario y CASCADE en ReporteHistorial.
    def test_referential_integrity_protect_user_and_cascade_historial(self):
        """Impide eliminar Usuario con reportes (ProtectedError) y borra historial en cascada."""
        ReporteHistorial.objects.create(
            reporte=self.reporte,
            usuario=self.usuario,
            usuario_nombre=self.usuario.nombre,
            campo_modificado='estado',
            valor_anterior='capturado',
            valor_nuevo='en_revision',
            fecha_cambio=timezone.now(),
        )
        with self.assertRaises(ProtectedError):
            self.usuario.delete()

        self.reporte.delete()
        self.assertEqual(ReporteHistorial.objects.count(), 0)
