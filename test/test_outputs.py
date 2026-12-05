"""
Suite de Pruebas de Output (Contratos de Respuesta, Serialización y Cabeceras).

Verifica la estructura exacta, campos calculados, exclusión de datos sensibles,
paginación, filtros, formato ISO de fechas y cabeceras HTTP de seguridad.
"""

from datetime import timedelta
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from reports.models import Localizacion, Reporte, Usuario


class OutputContractTests(TestCase):
    """Pruebas de contrato de salida de endpoints REST y vistas web."""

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
        self.localizacion = Localizacion.objects.create(
            id=1,
            nombre='Nivel Central - Túnel 4',
            activo=True,
        )
        self.reporte = Reporte.objects.create(
            titulo='Filtración en galería',
            descripcion='Goteo constante en sector norte',
            fecha_captura=timezone.now(),
            usuario=self.usuario,
            localizacion=self.localizacion,
            prioridad='Alta',
            estado='capturado',
        )

    def tearDown(self):
        cache.clear()

    # [OUTPUT] Verifica que el login retorne token y perfil de usuario sin exponer el PIN.
    def test_login_output_schema_excludes_pin(self):
        """Comprueba que POST /api/v1/auth/login/ devuelva token y usuario sin PIN."""
        res = self.client.post(
            '/api/v1/auth/login/',
            {'usuario_id': 10482, 'pin': '1234'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn('token', res.data)
        self.assertTrue(len(res.data['token']) > 10)
        self.assertIn('usuario', res.data)
        self.assertEqual(res.data['usuario']['usuario_id'], 10482)
        self.assertNotIn('pin', res.data['usuario'])

    # [OUTPUT] Verifica la estructura paginada y exclusión de PIN en /api/v1/usuarios/.
    def test_usuarios_output_pagination_and_no_pin(self):
        """Comprueba paginación estándar y ausencia de campo pin en /api/v1/usuarios/."""
        self.client.force_authenticate(user=self.django_user)
        res = self.client.get('/api/v1/usuarios/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        for key in ('count', 'next', 'previous', 'results'):
            self.assertIn(key, res.data)
        self.assertEqual(res.data['count'], 1)
        user_item = res.data['results'][0]
        self.assertEqual(user_item['nombre'], 'Sebastián Arredondo')
        self.assertNotIn('pin', user_item)

    # [OUTPUT] Verifica que ReporteSerializer incluya campos derivados de autor y localización.
    def test_reporte_output_includes_derived_fields(self):
        """Comprueba que el JSON de reporte incluya localizacion_nombre, usuario_nombre y ubicacion_texto."""
        self.client.force_authenticate(user=self.django_user)
        create_res = self.client.post(
            '/api/v1/reportes/',
            {
                'titulo': 'Reporte con campos derivados',
                'descripcion': 'Creado vía API',
                'fecha_captura': timezone.now().isoformat(),
                'prioridad': 'Media',
                'estado': 'capturado',
                'localizacion': self.localizacion.id,
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        res = self.client.get(f"/api/v1/reportes/{create_res.data['id']}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['localizacion_nombre'], 'Nivel Central - Túnel 4')
        self.assertEqual(res.data['usuario_nombre'], 'Sebastián Arredondo')
        self.assertEqual(res.data['usuario_cargo'], 'Prevencionista de Riesgos')
        self.assertEqual(res.data['ubicacion_texto'], 'Nivel Central - Túnel 4')

    # [OUTPUT] Verifica búsqueda textual (?search=) y ordenamiento (?ordering=) en reportes.
    def test_reporte_search_and_ordering_output(self):
        """Comprueba que ?search= y ?ordering= devuelvan los registros esperados en el orden correcto."""
        self.client.force_authenticate(user=self.django_user)
        Reporte.objects.create(
            titulo='Cable suelto en chancado',
            descripcion='Requiere revisión eléctrica',
            fecha_captura=timezone.now() - timedelta(hours=2),
            usuario=self.usuario,
            localizacion=self.localizacion,
            prioridad='Baja',
            estado='en_revision',
        )

        res_search = self.client.get('/api/v1/reportes/?search=chancado')
        self.assertEqual(res_search.status_code, status.HTTP_200_OK)
        self.assertEqual(res_search.data['count'], 1)
        self.assertEqual(res_search.data['results'][0]['titulo'], 'Cable suelto en chancado')

        res_order = self.client.get('/api/v1/reportes/?ordering=fecha_captura')
        self.assertEqual(res_order.status_code, status.HTTP_200_OK)
        self.assertEqual(res_order.data['results'][0]['titulo'], 'Cable suelto en chancado')

    # [OUTPUT] Verifica la estructura exacta de /api/v1/sync/pull/ y el filtrado delta (?since=).
    def test_sync_pull_output_structure_and_delta(self):
        """Comprueba la estructura de catálogos/reportes y el filtro incremental ?since=."""
        self.client.force_authenticate(user=self.django_user)
        res_full = self.client.get('/api/v1/sync/pull/')
        self.assertEqual(res_full.status_code, status.HTTP_200_OK)
        self.assertIn('server_timestamp', res_full.data)
        self.assertIn('catalogos', res_full.data)
        self.assertIn('localizaciones', res_full.data['catalogos'])
        self.assertIn('usuarios', res_full.data['catalogos'])
        self.assertIn('reportes', res_full.data)
        self.assertEqual(len(res_full.data['reportes']), 1)

        future_ts = (timezone.now() + timedelta(minutes=10)).isoformat()
        res_delta = self.client.get('/api/v1/sync/pull/', {'since': future_ts})
        self.assertEqual(res_delta.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_delta.data['reportes']), 0)

    # [OUTPUT] Verifica el contrato JSON y código HTTP 200 de /api/v1/health/.
    def test_health_check_output_contract(self):
        """Comprueba los campos de estado y conectividad en /api/v1/health/."""
        res = self.client.get('/api/v1/health/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['status'], 'healthy')
        self.assertEqual(res.data['database'], 'connected')
        self.assertIn('is_https', res.data)
        self.assertIn('server_timestamp', res.data)

    # [OUTPUT] Verifica que /auth/portal/ renderice HTML 200 OK correctamente.
    def test_auth_portal_web_view_renders_html(self):
        """Comprueba que GET /auth/portal/ retorne una página HTML válida."""
        res = self.client.get('/auth/portal/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn('text/html', res['Content-Type'])

    # [OUTPUT] Verifica la presencia de cabeceras HTTP de seguridad en respuestas de la API.
    def test_security_headers_present_on_responses(self):
        """Comprueba X-Content-Type-Options=nosniff y X-Frame-Options=DENY."""
        res = self.client.get('/api/v1/health/')
        self.assertEqual(res.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(res.headers.get('X-Frame-Options'), 'DENY')
