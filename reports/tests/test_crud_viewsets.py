"""
Pruebas Unitarias para controladores CRUD con ModelViewSet y DefaultRouter.

Este archivo valida las 5 operaciones fundamentales de la API navegable de DRF:
1. Listado general de reportes (`GET /api/v1/reportes/`).
2. Creación de un nuevo reporte (`POST /api/v1/reportes/`).
3. Consulta detallada de una incidencia (`GET /api/v1/reportes/<pk>/`).
4. Actualización completa o parcial de datos (`PUT /api/v1/reportes/<pk>/`).
5. Eliminación de un reporte del sistema (`DELETE /api/v1/reportes/<pk>/`).

Además, valida:
- Paginación estándar (StandardResultsPagination con ?page_size= y límite máximo).
- Búsqueda textual y ordenamiento multi-campo.
- Filtrado exacto por prioridad y estado.
- Endpoint de solo lectura para usuarios sin exposición del PIN.
- Autorización y permisos (IsAuthenticatedOrReadOnly e IsAuthorOrReadOnly).

Dónde se utiliza:
- En la suite de pruebas automatizadas del proyecto (`python manage.py test reports.tests.test_crud_viewsets`).
- Valida el comportamiento de `ReporteViewSet`, `LocalizacionViewSet` y `UsuarioViewSet`.
"""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient
from reports.models import Reporte, Localizacion, Usuario, ReporteHistorial


class ViewSetCrudTests(TestCase):
    """
    Verifica que los ViewSets conectados al DefaultRouter cumplan correctamente
    con las operaciones estándar de la API REST, incluyendo paginación, filtros y permisos.
    """
    def setUp(self):
        self.client = APIClient()
        self.usuario = Usuario.objects.create(
            usuario_id=10482,
            nombre='Sebastián Arredondo',
            correo='seb.arredondo@proton.me',
            cargo='Prevencionista',
            pin='1234',
            estado='activo',
        )
        self.localizacion = Localizacion.objects.create(
            id=1,
            nombre='Túnel 4',
            activo=True,
        )
        self.reporte = Reporte.objects.create(
            titulo='Incidencia Inicial',
            descripcion='Descripción de prueba',
            fecha_captura=timezone.now(),
            usuario=self.usuario,
            localizacion=self.localizacion,
            prioridad='Media',
            estado='capturado',
        )

        # Usuario autenticado por defecto asociado al operario autor
        self.django_user = User.objects.create_user(
            username=str(self.usuario.usuario_id),
            email=self.usuario.correo,
            password='pin'
        )
        self.client.force_authenticate(user=self.django_user)

    def test_api_root_lists_registered_viewsets(self):
        """Verifica que el router exponga los endpoints principales en la raíz de la API."""
        response = self.client.get('/api/v1/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('reportes', response.data)
        self.assertIn('localizaciones', response.data)
        self.assertIn('usuarios', response.data)

    def test_usuario_list_is_read_only_and_excludes_pin(self):
        """Verifica que usuarios sea un endpoint de solo lectura y no exponga el PIN."""
        response = self.client.get('/api/v1/usuarios/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['usuario_id'], self.usuario.usuario_id)
        self.assertNotIn('pin', response.data['results'][0])

        create_response = self.client.post(
            '/api/v1/usuarios/',
            {'usuario_id': 10483, 'nombre': 'Nuevo usuario'},
            format='json',
        )
        self.assertEqual(create_response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_reporte_list_get(self):
        """Verifica listar reportes (GET /api/v1/reportes/)."""
        response = self.client.get('/api/v1/reportes/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('count', response.data)
        self.assertIn('results', response.data)
        self.assertGreaterEqual(len(response.data['results']), 1)

    def test_reporte_list_filters_by_prioridad_and_estado(self):
        """Verifica filtrar reportes por prioridad y estado."""
        Reporte.objects.create(
            titulo='Reporte no coincidente',
            descripcion='No debe aparecer en el resultado filtrado',
            fecha_captura=timezone.now(),
            usuario=self.usuario,
            localizacion=self.localizacion,
            prioridad='Alta',
            estado='en_revision',
        )

        response = self.client.get(
            '/api/v1/reportes/?prioridad=Media&estado=capturado'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['titulo'], 'Incidencia Inicial')

    def test_reporte_list_supports_page_size_with_maximum(self):
        """Verifica page_size configurable con un límite máximo de 100 registros."""
        Reporte.objects.bulk_create([
            Reporte(
                titulo=f'Reporte de paginación {index}',
                descripcion='Reporte para probar paginación',
                fecha_captura=timezone.now(),
                usuario=self.usuario,
                localizacion=self.localizacion,
                prioridad='Media',
                estado='capturado',
            )
            for index in range(101)
        ])

        response = self.client.get('/api/v1/reportes/?page_size=1')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 102)
        self.assertEqual(len(response.data['results']), 1)

        response = self.client.get('/api/v1/reportes/?page_size=200')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 100)

    def test_reporte_create_post(self):
        """Verifica crear un reporte mediante POST."""
        payload = {
            'titulo': 'Nuevo Reporte DRF',
            'descripcion': 'Creado desde ModelViewSet',
            'fecha_captura': timezone.now().isoformat(),
            'prioridad': 'Alta',
            'estado': 'capturado',
            'localizacion': self.localizacion.id,
            'usuario': self.usuario.usuario_id,
        }
        response = self.client.post('/api/v1/reportes/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['titulo'], 'Nuevo Reporte DRF')
        self.assertEqual(response.data['localizacion'], self.localizacion.id)
        self.assertEqual(response.data['localizacion_nombre'], 'Túnel 4')
        self.assertEqual(response.data['usuario_nombre'], self.usuario.nombre)
        self.assertEqual(response.data['ubicacion_texto'], self.localizacion.nombre)

    def test_reporte_create_without_localizacion(self):
        """Verifica que un reporte sin localización maneje localizacion_nombre como null."""
        payload = {
            'titulo': 'Reporte sin sector físico',
            'fecha_captura': timezone.now().isoformat(),
            'prioridad': 'Baja',
            'estado': 'capturado',
            'localizacion': None,
        }
        response = self.client.post('/api/v1/reportes/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(response.data['localizacion'])
        self.assertIsNone(response.data['localizacion_nombre'])

    def test_reporte_detail_get(self):
        """Verifica obtener detalle de un registro específico (GET /api/v1/reportes/<pk>/)."""
        response = self.client.get(f'/api/v1/reportes/{self.reporte.pk}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['titulo'], 'Incidencia Inicial')
        self.assertEqual(response.data['localizacion'], self.localizacion.id)
        self.assertEqual(response.data['localizacion_nombre'], 'Túnel 4')

    def test_reporte_update_put(self):
        """Verifica actualizar un registro existente (PUT /api/v1/reportes/<pk>/)."""
        payload = {
            'titulo': 'Incidencia Modificada',
            'descripcion': 'Actualizada vía PUT',
            'fecha_captura': self.reporte.fecha_captura.isoformat(),
            'prioridad': 'Alta',
            'estado': 'en_revision',
        }
        response = self.client.put(f'/api/v1/reportes/{self.reporte.pk}/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.reporte.refresh_from_db()
        self.assertEqual(self.reporte.titulo, 'Incidencia Modificada')
        self.assertEqual(self.reporte.prioridad, 'Alta')

    def test_reporte_delete(self):
        """Verifica eliminar un registro (DELETE /api/v1/reportes/<pk>/)."""
        response = self.client.delete(f'/api/v1/reportes/{self.reporte.pk}/')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Reporte.objects.filter(pk=self.reporte.pk).exists())

    def test_reporte_create_unauthenticated_returns_401(self):
        """Verifica que un cliente no autenticado no pueda crear reportes (401 Unauthorized)."""
        self.client.force_authenticate(user=None)
        payload = {
            'titulo': 'Reporte anónimo no permitido',
            'fecha_captura': timezone.now().isoformat(),
            'prioridad': 'Alta',
            'estado': 'capturado',
        }
        response = self.client.post('/api/v1/reportes/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_reporte_update_by_different_user_returns_403(self):
        """Verifica que otro usuario no autor no pueda modificar el reporte (403 Forbidden)."""
        otro_user = User.objects.create_user(username='48291', email='otro@minera.cl', password='pin')
        self.client.force_authenticate(user=otro_user)

        payload = {
            'titulo': 'Intento de edición no autorizada',
            'fecha_captura': self.reporte.fecha_captura.isoformat(),
            'prioridad': 'Baja',
            'estado': 'resuelto',
        }
        response = self.client.put(f'/api/v1/reportes/{self.reporte.pk}/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_reporte_update_by_staff_allowed(self):
        """Verifica que un usuario staff/supervisor sí pueda modificar cualquier reporte."""
        admin_user = User.objects.create_user(username='admin', email='admin@minera.cl', password='admin', is_staff=True)
        self.client.force_authenticate(user=admin_user)

        payload = {
            'titulo': 'Edición por Administrador',
            'fecha_captura': self.reporte.fecha_captura.isoformat(),
            'prioridad': 'Alta',
            'estado': 'resuelto',
        }
        response = self.client.put(f'/api/v1/reportes/{self.reporte.pk}/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.reporte.refresh_from_db()
        self.assertEqual(self.reporte.titulo, 'Edición por Administrador')

    def test_reporte_create_by_staff_non_numeric_username_does_not_crash(self):
        """Verifica que un usuario staff con username no numérico ('admin') pueda crear reportes sin error 500."""
        admin_user = User.objects.create_user(username='admin_boss', is_staff=True)
        self.client.force_authenticate(user=admin_user)

        payload = {
            'titulo': 'Reporte creado por staff',
            'fecha_captura': timezone.now().isoformat(),
            'prioridad': 'Alta',
            'estado': 'capturado',
            'localizacion': self.localizacion.id,
            'usuario': self.usuario.usuario_id,
        }
        response = self.client.post('/api/v1/reportes/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['titulo'], 'Reporte creado por staff')

    def test_localizacion_create_unauthenticated_returns_401(self):
        """Verifica que crear localizaciones requiera autenticación (401 Unauthorized para anónimos)."""
        self.client.force_authenticate(user=None)
        payload = {'id': 99, 'nombre': 'Nuevo Sector', 'activo': True}
        response = self.client.post('/api/v1/localizaciones/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_reporte_list_unauthenticated_returns_401(self):
        """Verifica que listar reportes sin autenticación retorne 401 Unauthorized."""
        self.client.force_authenticate(user=None)
        response = self.client.get('/api/v1/reportes/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_reporte_list_non_staff_only_sees_own_reports(self):
        """Verifica que un usuario no staff/admin solo vea sus propios reportes en el listado."""
        otro_usuario = Usuario.objects.create(
            usuario_id=48291,
            nombre='Carlos Mendoza',
            correo='carlos@minera.cl',
            cargo='Supervisor',
            pin='4321',
            estado='activo',
        )
        otro_reporte = Reporte.objects.create(
            titulo='Reporte de otro usuario',
            descripcion='No debe ser visible para 10482',
            fecha_captura=timezone.now(),
            usuario=otro_usuario,
            localizacion=self.localizacion,
            prioridad='Alta',
            estado='capturado',
        )

        # Usuario 10482 (no staff) solo debe ver self.reporte
        response = self.client.get('/api/v1/reportes/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['id'], self.reporte.id)

        # No puede ver el detalle de otro usuario
        detail_response = self.client.get(f'/api/v1/reportes/{otro_reporte.pk}/')
        self.assertEqual(detail_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_reporte_list_and_detail_staff_or_admin_sees_all(self):
        """Verifica que un usuario staff o superuser pueda ver reportes de todos los usuarios."""
        otro_usuario = Usuario.objects.create(
            usuario_id=48291,
            nombre='Carlos Mendoza',
            correo='carlos@minera.cl',
            cargo='Supervisor',
            pin='4321',
            estado='activo',
        )
        otro_reporte = Reporte.objects.create(
            titulo='Reporte de otro usuario',
            descripcion='Visible para staff/admin',
            fecha_captura=timezone.now(),
            usuario=otro_usuario,
            localizacion=self.localizacion,
            prioridad='Alta',
            estado='capturado',
        )

        staff_user = User.objects.create_user(username='supervisor', is_staff=True)
        self.client.force_authenticate(user=staff_user)

        response = self.client.get('/api/v1/reportes/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 2)

        detail_response = self.client.get(f'/api/v1/reportes/{otro_reporte.pk}/')
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)

    def test_historial_list_non_staff_only_sees_own_reports_history(self):
        """Verifica que /api/v1/historial/ filtre por autor para no-staff y muestre todo a staff."""
        otro_usuario = Usuario.objects.create(
            usuario_id=48291,
            nombre='Carlos Mendoza',
            correo='carlos@minera.cl',
            cargo='Supervisor',
            pin='4321',
            estado='activo',
        )
        otro_reporte = Reporte.objects.create(
            titulo='Reporte ajeno',
            descripcion='Detalle',
            fecha_captura=timezone.now(),
            usuario=otro_usuario,
            localizacion=self.localizacion,
            prioridad='Media',
            estado='capturado',
        )
        ReporteHistorial.objects.create(
            reporte=self.reporte,
            usuario=self.usuario,
            campo_modificado='estado',
            valor_anterior='capturado',
            valor_nuevo='en_revision',
            fecha_cambio=timezone.now(),
        )
        ReporteHistorial.objects.create(
            reporte=otro_reporte,
            usuario=otro_usuario,
            campo_modificado='estado',
            valor_anterior='capturado',
            valor_nuevo='resuelto',
            fecha_cambio=timezone.now(),
        )

        # No staff solo ve el historial de su propio reporte
        res_user = self.client.get('/api/v1/historial/')
        self.assertEqual(res_user.status_code, status.HTTP_200_OK)
        self.assertEqual(res_user.data['count'], 1)
        self.assertEqual(res_user.data['results'][0]['reporte'], self.reporte.id)

        # Staff ve todo el historial
        staff_user = User.objects.create_user(username='admin_staff', is_staff=True)
        self.client.force_authenticate(user=staff_user)
        res_staff = self.client.get('/api/v1/historial/')
        self.assertEqual(res_staff.status_code, status.HTTP_200_OK)
        self.assertEqual(res_staff.data['count'], 2)
