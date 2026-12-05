"""
Suite de Pruebas de Permisos, Aislamiento y Seguridad.

Valida el aislamiento de reportes por rol (operario vs staff/admin),
flujos completos de OTP, prevención de enumeración de usuarios y acceso al Django Admin.
"""

from datetime import timedelta
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from reports.models import CodigoVerificacion, Localizacion, Reporte, ReporteHistorial, Usuario


class PermissionsAndSecurityTests(TestCase):
    """Pruebas de autorización por rol, OTP y endurecimiento de seguridad."""

    def setUp(self):
        cache.clear()
        mail.outbox.clear()
        self.client = APIClient()
        self.op1 = Usuario.objects.create(
            usuario_id=10482,
            nombre='Sebastián Arredondo',
            correo='sebastian@minera.cl',
            cargo='Prevencionista',
            pin='1234',
            estado='activo',
        )
        self.op2 = Usuario.objects.create(
            usuario_id=48291,
            nombre='Carlos Mendoza',
            correo='carlos@minera.cl',
            cargo='Supervisor',
            pin='4321',
            estado='activo',
        )
        self.user_op1 = User.objects.create_user(username='10482', password='pin')
        self.user_op2 = User.objects.create_user(username='48291', password='pin')
        self.user_staff = User.objects.create_user(username='supervisor', password='adm', is_staff=True)
        self.user_admin = User.objects.create_superuser(username='rootadmin', email='a@a.cl', password='adm')

        self.loc = Localizacion.objects.create(id=1, nombre='Plataforma Norte', activo=True)
        self.rep1 = Reporte.objects.create(
            titulo='Reporte de OP1',
            descripcion='Solo OP1 y staff',
            fecha_captura=timezone.now(),
            usuario=self.op1,
            localizacion=self.loc,
            prioridad='Alta',
            estado='capturado',
        )
        self.rep2 = Reporte.objects.create(
            titulo='Reporte de OP2',
            descripcion='Solo OP2 y staff',
            fecha_captura=timezone.now(),
            usuario=self.op2,
            localizacion=self.loc,
            prioridad='Media',
            estado='capturado',
        )

    def tearDown(self):
        cache.clear()
        mail.outbox.clear()

    # [SEGURIDAD/AISLAMIENTO] Verifica que cada operario no-staff vea únicamente sus propios reportes.
    def test_non_staff_users_only_see_their_own_reports_and_history(self):
        """Asegura que OP1 solo liste su reporte y su historial, nunca los de OP2."""
        ReporteHistorial.objects.create(
            reporte=self.rep1,
            usuario=self.op1,
            usuario_nombre=self.op1.nombre,
            campo_modificado='estado',
            valor_anterior='capturado',
            valor_nuevo='en_revision',
            fecha_cambio=timezone.now(),
        )
        ReporteHistorial.objects.create(
            reporte=self.rep2,
            usuario=self.op2,
            usuario_nombre=self.op2.nombre,
            campo_modificado='estado',
            valor_anterior='capturado',
            valor_nuevo='resuelto',
            fecha_cambio=timezone.now(),
        )

        self.client.force_authenticate(user=self.user_op1)
        res_rep = self.client.get('/api/v1/reportes/')
        self.assertEqual(res_rep.status_code, status.HTTP_200_OK)
        self.assertEqual(res_rep.data['count'], 1)
        self.assertEqual(res_rep.data['results'][0]['id'], self.rep1.id)

        res_hist = self.client.get('/api/v1/historial/')
        self.assertEqual(res_hist.status_code, status.HTTP_200_OK)
        self.assertEqual(res_hist.data['count'], 1)
        self.assertEqual(res_hist.data['results'][0]['reporte'], self.rep1.id)

    # [SEGURIDAD/AISLAMIENTO] Verifica que un usuario no-staff con username no numérico no vea reportes.
    def test_non_staff_non_numeric_username_sees_zero_reports(self):
        """Evita filtraciones si existe un usuario Django no-staff sin ID numérico de operario."""
        invitado = User.objects.create_user(username='invitado_web', password='123')
        self.client.force_authenticate(user=invitado)
        res = self.client.get('/api/v1/reportes/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['count'], 0)

    # [SEGURIDAD/ROLES] Verifica que tanto staff como superuser puedan visualizar todos los reportes.
    def test_staff_and_superuser_can_view_all_reports(self):
        """Comprueba que is_staff y is_superuser accedan al total de reportes."""
        for privileged in (self.user_staff, self.user_admin):
            self.client.force_authenticate(user=privileged)
            res = self.client.get('/api/v1/reportes/')
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.assertEqual(res.data['count'], 2)

    # [SEGURIDAD/OTP] Verifica respuesta neutral anti-enumeración en solicitud OTP de ID inexistente.
    def test_request_pin_reset_prevents_user_enumeration(self):
        """Retorna 200 neutral con correo enmascarado genérico y sin despachar emails."""
        res = self.client.post('/api/v1/auth/request-pin-reset/', {'usuario_id': 99999}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['correo_enmascarado'], '******@******')
        self.assertEqual(len(mail.outbox), 0)

    # [SEGURIDAD/OTP] Verifica el ciclo completo de OTP: generación, expiración, uso único y login nuevo.
    def test_otp_full_lifecycle_and_single_use_enforcement(self):
        """Valida que el OTP expire correctamente, se consuma una sola vez y actualice el PIN."""
        res_req = self.client.post('/api/v1/auth/request-pin-reset/', {'usuario_id': 10482}, format='json')
        self.assertEqual(res_req.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)

        otp_obj = CodigoVerificacion.objects.filter(usuario=self.op1, utilizado=False).latest('created_at')

        # Código incorrecto debe fallar
        res_bad = self.client.post(
            '/api/v1/auth/verify-pin-reset/',
            {'usuario_id': 10482, 'codigo': '000000', 'nuevo_pin': '9876'},
            format='json',
        )
        self.assertEqual(res_bad.status_code, status.HTTP_400_BAD_REQUEST)

        # Código válido actualiza el PIN
        res_ok = self.client.post(
            '/api/v1/auth/verify-pin-reset/',
            {'usuario_id': 10482, 'codigo': otp_obj.codigo, 'nuevo_pin': '9876'},
            format='json',
        )
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)

        # Reutilizar el mismo OTP debe fallar (un solo uso)
        res_reuse = self.client.post(
            '/api/v1/auth/verify-pin-reset/',
            {'usuario_id': 10482, 'codigo': otp_obj.codigo, 'nuevo_pin': '1111'},
            format='json',
        )
        self.assertEqual(res_reuse.status_code, status.HTTP_400_BAD_REQUEST)

        # Login con el nuevo PIN debe funcionar
        res_login = self.client.post(
            '/api/v1/auth/login/',
            {'usuario_id': 10482, 'pin': '9876'},
            format='json',
        )
        self.assertEqual(res_login.status_code, status.HTTP_200_OK)

    # [SEGURIDAD/OTP] Verifica rechazo de un código OTP expirado por tiempo.
    def test_expired_otp_is_rejected(self):
        """Rechaza códigos OTP cuya fecha expira_en ya pasó."""
        otp = CodigoVerificacion.objects.create(
            usuario=self.op1,
            correo=self.op1.correo,
            codigo='654321',
            expira_en=timezone.now() - timedelta(minutes=1),
        )
        res = self.client.post(
            '/api/v1/auth/verify-pin-reset/',
            {'usuario_id': 10482, 'codigo': otp.codigo, 'nuevo_pin': '9876'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    # [SEGURIDAD/ADMIN] Verifica control de acceso al panel /admin/ según rol del usuario.
    def test_django_admin_access_restricted_to_staff(self):
        """Redirige anónimos/no-staff en /admin/ y permite acceso 200 OK a superuser."""
        res_anon = self.client.get('/admin/')
        self.assertEqual(res_anon.status_code, status.HTTP_302_FOUND)

        self.client.force_login(self.user_op1)
        res_non_staff = self.client.get('/admin/')
        self.assertEqual(res_non_staff.status_code, status.HTTP_302_FOUND)

        self.client.force_login(self.user_admin)
        res_admin = self.client.get('/admin/')
        self.assertEqual(res_admin.status_code, status.HTTP_200_OK)
