"""
Suite de Pruebas de Carga, Volumen y Rendimiento.

Evalúa el comportamiento del backend bajo lotes masivos (sync/push, sync/pull),
grandes volúmenes de registros paginados, búsquedas repetidas y ráfagas de peticiones.
"""

import time
import uuid
from datetime import timedelta
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from reports.models import Localizacion, Reporte, ReporteHistorial, Usuario


class LoadAndStressTests(TestCase):
    """Pruebas de carga, rendimiento, paginación masiva e idempotencia en lote."""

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
        self.staff_user = User.objects.create_user(
            username='admin_load',
            email='admin@minera.cl',
            password='adm',
            is_staff=True,
        )
        self.localizacion = Localizacion.objects.create(
            id=1,
            nombre='Nivel Central - Túnel 4',
            activo=True,
        )

    def tearDown(self):
        cache.clear()

    # [CARGA/BATCH] Verifica inserción masiva e idempotencia de 200 reportes y 200 historiales en sync/push.
    def test_sync_push_bulk_200_reports_and_idempotency(self):
        """Sube 200 reportes + 200 historiales en un lote y valida cero duplicados al reintentar."""
        self.client.force_authenticate(user=self.staff_user)
        now_iso = timezone.now().isoformat()
        reportes_payload = []
        historial_payload = []

        for i in range(200):
            rep_uuid = str(uuid.uuid4())
            reportes_payload.append({
                'local_id': i + 1,
                'uuid': rep_uuid,
                'titulo': f'Incidencia masiva #{i}',
                'descripcion': f'Descripción generada en prueba de carga #{i}',
                'fecha_captura': now_iso,
                'prioridad': ['Alta', 'Media', 'Baja'][i % 3],
                'estado': 'capturado',
                'usuario_id': self.usuario.usuario_id,
                'ubicacion_id': self.localizacion.id,
            })
            historial_payload.append({
                'local_id': i + 1,
                'uuid': str(uuid.uuid4()),
                'reporte_uuid': rep_uuid,
                'usuario_id': self.usuario.usuario_id,
                'usuario_nombre': self.usuario.nombre,
                'campo_modificado': 'estado',
                'valor_anterior': 'capturado',
                'valor_nuevo': 'en_revision',
                'fecha_cambio': now_iso,
            })

        t0 = time.monotonic()
        res1 = self.client.post(
            '/api/v1/sync/push/',
            {'reportes': reportes_payload, 'historial': historial_payload},
            format='json',
        )
        elapsed = time.monotonic() - t0

        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        self.assertEqual(Reporte.objects.count(), 200)
        self.assertEqual(ReporteHistorial.objects.count(), 200)
        self.assertLess(elapsed, 15.0)

        # Reenvío idéntico (simula reintento por corte de red)
        res2 = self.client.post(
            '/api/v1/sync/push/',
            {'reportes': reportes_payload, 'historial': historial_payload},
            format='json',
        )
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        self.assertEqual(Reporte.objects.count(), 200)
        self.assertEqual(ReporteHistorial.objects.count(), 200)
        push_rpm = int(60.0 / max(elapsed, 0.001))
        print(f"\n[LOAD_RESULT] sync_push (200 reportes + 200 historial): {elapsed:.3f}s | brecha estimada: ~{push_rpm} req/min")

    # [CARGA/PAGINACIÓN] Verifica paginación y límite máximo (100) sobre 500 reportes almacenados.
    def test_reportes_pagination_under_500_records(self):
        """Comprueba page_size máximo de 100 y respuesta rápida sobre 500 reportes."""
        now = timezone.now()
        Reporte.objects.bulk_create([
            Reporte(
                titulo=f'Reporte volumen {i}',
                descripcion='Carga de datos para paginación',
                fecha_captura=now - timedelta(seconds=i),
                usuario=self.usuario,
                localizacion=self.localizacion,
                prioridad='Media',
                estado='capturado',
            )
            for i in range(500)
        ])

        self.client.force_authenticate(user=self.staff_user)

        t0 = time.monotonic()
        res_max = self.client.get('/api/v1/reportes/?page_size=500')
        elapsed = time.monotonic() - t0

        self.assertEqual(res_max.status_code, status.HTTP_200_OK)
        self.assertEqual(res_max.data['count'], 500)
        self.assertEqual(len(res_max.data['results']), 100)
        self.assertLess(elapsed, 3.0)

        res_page_5 = self.client.get('/api/v1/reportes/?page=5&page_size=100')
        self.assertEqual(res_page_5.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_page_5.data['results']), 100)
        print(f"\n[LOAD_RESULT] paginacion_reportes (500 registros, page_size=100): {elapsed:.3f}s")

    # [CARGA/SYNC_PULL] Verifica descarga masiva de 300 reportes en /api/v1/sync/pull/.
    def test_sync_pull_300_records_performance(self):
        """Mide que la serialización completa de 300 reportes en sync/pull responda dentro del umbral."""
        now = timezone.now()
        Reporte.objects.bulk_create([
            Reporte(
                titulo=f'Sync pull item {i}',
                descripcion='Detalle pull',
                fecha_captura=now,
                usuario=self.usuario,
                localizacion=self.localizacion,
                prioridad='Baja',
                estado='capturado',
            )
            for i in range(300)
        ])

        self.client.force_authenticate(user=self.staff_user)
        t0 = time.monotonic()
        res = self.client.get('/api/v1/sync/pull/')
        elapsed = time.monotonic() - t0

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res.data['reportes']), 100)
        self.assertLess(elapsed, 5.0)
        pull_rpm = int(60.0 / max(elapsed, 0.001))
        print(f"\n[LOAD_RESULT] sync_pull (100/300 reportes): {elapsed:.3f}s | brecha estimada: ~{pull_rpm} req/min")

    # [CARGA/RÁFAGA] Verifica estabilidad y latencia ante ráfaga de 50 consultas consecutivas.
    def test_burst_50_health_and_search_requests(self):
        """Ejecuta 50 peticiones de health check y 30 búsquedas seguidas verificando 200 OK."""
        now = timezone.now()
        Reporte.objects.bulk_create([
            Reporte(
                titulo=f'Falla eléctrica sector {i}',
                descripcion='Prueba de ráfaga de búsqueda',
                fecha_captura=now,
                usuario=self.usuario,
                localizacion=self.localizacion,
                prioridad='Alta',
                estado='capturado',
            )
            for i in range(100)
        ])

        t0 = time.monotonic()
        for _ in range(50):
            res_health = self.client.get('/api/v1/health/')
            self.assertEqual(res_health.status_code, status.HTTP_200_OK)

        self.client.force_authenticate(user=self.staff_user)
        for _ in range(30):
            res_search = self.client.get('/api/v1/reportes/?search=eléctrica')
            self.assertEqual(res_search.status_code, status.HTTP_200_OK)
            self.assertEqual(res_search.data['count'], 100)

        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 10.0)
        print(f"\n[LOAD_RESULT] rafaga (50 health + 30 search): {elapsed:.3f}s")
