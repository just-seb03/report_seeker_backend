# Auditoría de Seguridad, Optimización y Preparación para Producción — Report Seeker Backend

Este documento recoge el análisis completo del repositorio `report_seeker_backend`, identificando **brechas de seguridad**, **problemas de configuración para producción** y **cuellos de botella de rendimiento**, junto con sus soluciones concretas.

---

## Resumen Ejecutivo

| Categoría | Hallazgos Críticos | Hallazgos Altos | Hallazgos Medios / Optimización |
| :--- | :---: | :---: | :---: |
| **Autenticación y Control de Acceso** | 2 | 3 | 1 |
| **Validación de Archivos y Entradas** | 0 | 1 | 0 |
| **Configuración e Infraestructura** | 1 | 3 | 2 |
| **Rendimiento y Base de Datos** | 0 | 1 | 3 |

> **Conclusión principal:** El proyecto cuenta con buenas bases defensivas (bloqueo por intentos fallidos en login, OTP con expiración y límite de 5 intentos, aislamiento por autor en `/api/v1/reportes/` y `/api/v1/historial/`, cabeceras `nosniff` y `X-Frame-Options: DENY`), pero **no debe exponerse a producción tal como está** debido principalmente a endpoints críticos sin autenticación (`pin-recovery`, `sync/push`, `sync/pull`, `usuarios`), un bypass en validación de imágenes Base64 y el uso de `runserver` + `DEBUG=True` por defecto.

---

## 1. Brechas de Seguridad (Críticas y Altas)

### [C-1] Toma de cuentas sin autenticación ni OTP en `PinRecoveryView`
- **Ubicación:** [reports/views/auth_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/auth_views.py#L176-L212), [reports/serializers/auth.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/serializers/auth.py#L49-L92)
- **Problema:** `POST /api/v1/auth/pin-recovery/` tiene `permission_classes = [AllowAny]` y no exige OTP ni contraseña actual. Además, en `PinRecoverySerializer` el campo `correo` es opcional (`required=False`). Cualquier atacante en internet puede enviar un `usuario_id` de 5 dígitos y un `nuevo_pin` para **sobrescribir el PIN de cualquier trabajador activo**. Tampoco tiene `throttle_scope`.
- **Solución:**
  1. Eliminar este endpoint público en producción o restringirlo exclusivamente a administradores (`permission_classes = [IsAdminUser]`).
  2. Forzar que los trabajadores recuperen su PIN únicamente mediante el flujo OTP (`RequestPinResetView` + `VerifyPinResetView`).

```python
# reports/views/auth_views.py
from rest_framework.permissions import IsAdminUser

class PinRecoveryView(APIView):
    # Solo administradores pueden hacer reset directo sin OTP
    permission_classes = [IsAdminUser]
```

---

### [C-2] Sincronización offline (`sync/push/` y `sync/pull/`) completamente pública
- **Ubicación:** [reports/views/sync_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/sync_views.py#L48), [reports/views/sync_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/sync_views.py#L81)
- **Problema:** Tanto `SyncPushView` como `SyncPullView` usan `permission_classes = [AllowAny]`:
  - Cualquier usuario anónimo puede consultar `GET /api/v1/sync/pull/` y descargar **toda la nómina de usuarios activos** (IDs, nombres, correos, cargos), localizaciones y reportes de la faena.
  - Cualquier atacante puede enviar `POST /api/v1/sync/push/` para **inyectar reportes falsos**, sobrescribir reportes existentes por UUID o llenar el disco con imágenes de hasta 10 MB.
- **Solución:** Exigir autenticación por token (`IsAuthenticated`) en ambos endpoints (la app móvil ya recibe el `token` DRF en `POST /api/v1/auth/login/`) y validar en `procesar_push_sincronizacion` que un usuario no-staff solo pueda crear/actualizar reportes propios.

```python
# reports/views/sync_views.py
from rest_framework.permissions import IsAuthenticated

class SyncPushView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_scope = 'sync_push'
    ...

class SyncPullView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_scope = 'sync_pull'
    ...
```

---

### [A-1] Bypass de validación de Magic Bytes en `Base64ImageField`
- **Ubicación:** [reports/serializers/common.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/serializers/common.py#L73-L111)
- **Problema:** En la línea 73 se inicializa `ext = 'webp'` por defecto, y en las líneas 104-106 existe una condición de respaldo:
  ```python
  elif len(decoded_bytes) > 0 and ext in ('webp', 'png', 'jpg'):
      es_valido = True
  ```
  Como `ext` siempre toma `'webp'`, `'png'` o `'jpg'`, **cualquier archivo Base64 no vacío** (scripts, HTML, binarios ejecutables) pasa la validación aunque no tenga firma binaria de imagen.
- **Solución:** Eliminar la rama `elif` permisiva en producción y verificar la integridad real de la imagen con `Pillow` (`Image.open(...).verify()`):

```python
import io
from PIL import Image

# Eliminar el elif permisivo y validar que realmente sea una imagen decodificable por Pillow:
if not es_valido:
    raise serializers.ValidationError(
        "El archivo subido no corresponde a un formato de imagen permitido (PNG, JPEG, WebP)."
    )

try:
    with Image.open(io.BytesIO(decoded_bytes)) as img:
        img.verify()
except Exception:
    raise serializers.ValidationError("El contenido de la imagen está corrupto o no es válido.")
```

---

### [A-2] Exposición pública del directorio de trabajadores en `/api/v1/usuarios/`
- **Ubicación:** [reports/views/crud_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/crud_views.py#L123-L132)
- **Problema:** `UsuarioViewSet` tiene `permission_classes = [AllowAny]`. Aunque no expone el PIN, permite enumerar públicamente todos los `usuario_id` (que son el identificador de inicio de sesión), nombres completos, cargos y correos corporativos.
- **Solución:** Exigir `IsAuthenticated` y restringir el listado completo a `is_staff` (permitiendo a operarios ver únicamente su propio perfil).

---

### [A-3] Ataques de fuerza bruta y enumeración en `ChangeEmailView` y `VerifyWorkerView`
- **Ubicación:** [reports/views/auth_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/auth_views.py#L146-L173), [reports/views/auth_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/auth_views.py#L215-L246)
- **Problema:**
  - `ChangeEmailView` valida el PIN del usuario (`ChangeEmailSerializer`) pero **no implementa bloqueo de cuenta ni `throttle_scope`**; un atacante podría probar PINs de 4 dígitos (10.000 combinaciones) por esta ruta esquivando el bloqueo de `LoginView`.
  - `VerifyWorkerView` valida `usuario_id + correo` sin `throttle_scope` dedicado, facilitando confirmación de pares válidos.
- **Solución:**
  1. Exigir `IsAuthenticated` en `ChangeEmailView` (validando que el usuario autenticado coincida con `usuario_id`) y agregar `throttle_scope = 'login'` (o un scope dedicado) + bloqueo temporal tras 5 PINs erróneos.
  2. Agregar `throttle_scope = 'login'` en `VerifyWorkerView`.

---

### [A-4] Devolución del PIN en texto plano en respuestas JSON
- **Ubicación:** [reports/views/auth_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/auth_views.py#L211), [reports/views/auth_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/auth_views.py#L330)
- **Problema:** Tanto `PinRecoveryView` como `VerifyPinResetView` incluyen `'pin': nuevo_pin` en el cuerpo de la respuesta HTTP. Esto puede quedar registrado en logs de proxies, historiales de red o herramientas de monitoreo.
- **Solución:** Eliminar la clave `'pin'` de ambas respuestas; retornar únicamente `'status'`, `'message'` y `'usuario_id'`.

---

## 2. Problemas de Configuración e Infraestructura para Producción

### [P-1] `DEBUG = True` por defecto y clave de respaldo en código
- **Ubicación:** [config/settings.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/config/settings.py#L35-L43)
- **Problema:** Si se despliega sin definir `DJANGO_DEBUG=False`, Django expondrá trazas completas, variables de entorno y rutas internas en páginas de error 500.
- **Solución:** En el entorno de producción (`.env` o systemd), fijar obligatoriamente:
  ```env
  DJANGO_DEBUG=False
  DJANGO_SECRET_KEY=<clave_aleatoria_de_64+_caracteres>
  ```
  *(Nota: `config/settings.py` ya lanza `ImproperlyConfigured` si `DEBUG=False` y falta `DJANGO_SECRET_KEY`).*

---

### [P-2] `ALLOWED_HOSTS = ['*']` por defecto
- **Ubicación:** [config/settings.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/config/settings.py#L46-L50)
- **Problema:** Aceptar cualquier cabecera `Host` expone la aplicación a ataques de *Host Header Injection* (envenenamiento de caché o enlaces generados por Django).
- **Solución:** Definir explícitamente en `.env`:
  ```env
  DJANGO_ALLOWED_HOSTS=fedora.tail655576.ts.net,127.0.0.1,localhost
  ```

---

### [P-3] Faltan directivas HTTPS estrictas para cookies y HSTS
- **Ubicación:** [config/settings.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/config/settings.py#L239-L247)
- **Problema:** Están configurados `CSRF_COOKIE_HTTPONLY = True` y `SESSION_COOKIE_HTTPONLY = True`, pero cuando `DEBUG = False` faltan `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` y HSTS.
- **Solución:** Agregar al final de `config/settings.py`:
  ```python
  if not DEBUG:
      SESSION_COOKIE_SECURE = True
      CSRF_COOKIE_SECURE = True
      SECURE_HSTS_SECONDS = 31536000
      SECURE_HSTS_INCLUDE_SUBDOMAINS = True
      SECURE_REFERRER_POLICY = 'same-origin'
  ```

---

### [P-4] Servidor de desarrollo (`runserver`) y archivos estáticos/multimedia con `DEBUG=False`
- **Ubicación:** [start_tunnel.sh](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/start_tunnel.sh#L26), [start_services.sh](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/start_services.sh#L56), [config/urls.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/config/urls.py#L31-L34)
- **Problema:**
  1. `manage.py runserver` es un servidor de desarrollo sin manejo real de concurrencia ni estabilidad para producción.
  2. En [config/urls.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/config/urls.py#L32-L34), las rutas `STATIC_URL` y `MEDIA_URL` solo se montan cuando `if settings.DEBUG:`. Al pasar a `DEBUG=False`, el CSS del Django Admin y las fotografías subidas dejarán de servirse (404).
- **Solución:**
  1. Instalar **Gunicorn** y **WhiteNoise** (`uv pip install gunicorn whitenoise`).
  2. Ejecutar `python manage.py collectstatic --noinput` y agregar `'whitenoise.middleware.WhiteNoiseMiddleware'` después de `SecurityMiddleware` para estáticos.
  3. Servir `/media/` mediante un proxy inverso (Nginx/Caddy) delante de Gunicorn, apuntando Tailscale Funnel hacia Nginx/Caddy en lugar de directamente a `runserver`.
  4. Levantar Gunicorn con múltiples workers (ej. `--workers 3 --bind 127.0.0.1:8000 config.wsgi:application`).

---

### [P-5] Credenciales de base de datos por defecto (`root` / `123456`)
- **Ubicación:** [config/settings.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/config/settings.py#L141-L154)
- **Problema:** Usa `root` y contraseña débil `123456` como valores por defecto.
- **Solución:** Crear un usuario de MySQL dedicado con permisos únicamente sobre `report_seeker_db` y pasar `DB_USER`, `DB_PASSWORD`, `DB_NAME` y `DB_HOST` por `.env`.

---

### [P-6] Caché en memoria (`LocMemCache`) para Rate Limiting y Account Lockout
- **Ubicación:** [config/settings.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/config/settings.py) (sin bloque `CACHES`), [reports/views/auth_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/auth_views.py#L84-L119)
- **Problema:** Sin `CACHES` explícito, Django usa `LocMemCache` por proceso. Al ejecutar Gunicorn con varios workers, cada worker tiene su propia memoria: un atacante puede superar el límite de 5 intentos de login o los throttles de DRF repartiendo peticiones entre workers, y todo bloqueo se borra si el proceso se reinicia.
- **Solución:** Configurar **Redis** como backend de caché compartido:
  ```python
  CACHES = {
      'default': {
          'BACKEND': 'django.core.cache.backends.redis.RedisCache',
          'LOCATION': os.environ.get('REDIS_URL', 'redis://127.0.0.1:6379/1'),
      }
  }
  ```

---

## 3. Problemas de Optimización y Rendimiento

### [O-1] Consultas N+1 en `procesar_push_sincronizacion`
- **Ubicación:** [reports/services/sync_service.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/services/sync_service.py#L50-L132)
- **Problema:** Dentro de los bucles `for rep in reportes_data:` y `for hist in historial_data:`, se realizan múltiples consultas individuales por cada registro (`Usuario.objects.filter(...).first()`, `Localizacion.objects.filter(...).first()`, `Reporte.objects.update_or_create(...)`, `reporte_obj.save()`). Para 200 reportes + 200 historiales esto genera más de 1.000 queries dentro de una misma transacción.
- **Solución:** Pre-cargar en memoria usando `in_bulk()` antes de iterar:
  ```python
  usuario_ids = {r.get('usuario_id') for r in reportes_data if r.get('usuario_id')}
  usuario_ids |= {h.get('usuario_id') for h in historial_data if h.get('usuario_id')}
  usuarios_map = Usuario.objects.in_bulk(usuario_ids)

  loc_ids = {r.get('ubicacion_id') for r in reportes_data if r.get('ubicacion_id')}
  locs_map = Localizacion.objects.in_bulk(loc_ids)
  ```
  Y en el bucle de historial, usar un diccionario de `Reporte` pre-cargado por `uuid` (`Reporte.objects.in_bulk(rep_uuids, field_name='uuid')`) en lugar de consultar uno por uno.

---

### [O-2] Falta `select_related` en `obtener_conjuntos_pull`
- **Ubicación:** [reports/services/sync_service.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/services/sync_service.py#L158-L162)
- **Problema:** `reportes_qs` no incluye `.select_related('localizacion', 'usuario')`. Si `ReportePullSerializer` accede a campos relacionados por cada reporte, dispara consultas adicionales por cada fila.
- **Solución:** Agregar `.select_related('localizacion', 'usuario')` en ambas ramas de `obtener_conjuntos_pull`.

---

### [O-3] Consultas sin tope en `sync/pull/` con `since` y lotes sin límite en `sync/push/`
- **Ubicación:** [reports/services/sync_service.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/services/sync_service.py#L158), [reports/views/sync_views.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/reports/views/sync_views.py#L51-L63)
- **Problema:**
  - Cuando `since` es omitido se limita a `[:100]`, pero si un cliente envía `?since=2020-01-01T00:00:00Z`, devuelve **todos los registros históricos de la tabla** sin límite ni paginación.
  - `SyncPushPayloadSerializer` no limita el máximo de elementos en `reportes` o `historial` por petición; un lote gigante puede agotar RAM o causar timeout del worker.
- **Solución:**
  1. Aplicar un tope máximo también cuando existe `since_dt` (ej. `[:200]`) o paginar por cursor/timestamp.
  2. Validar `max_length=200` en las listas de `SyncPushPayloadSerializer` (`serializers.ListField(..., max_length=200)`).

---

### [O-4] Sin reutilización de conexiones a MySQL (`CONN_MAX_AGE`)
- **Ubicación:** [config/settings.py](file:///home/sebastian/Proyectos/Desarrollo/report_seeker_backend/config/settings.py#L141-L154)
- **Problema:** Django cierra la conexión TCP con MySQL al terminar cada petición HTTP si `CONN_MAX_AGE` no está definido (valor por defecto `0`).
- **Solución:** Configurar conexiones persistentes en `DATABASES['default']`:
  ```python
  'CONN_MAX_AGE': int(os.environ.get('DB_CONN_MAX_AGE', '60')),
  'CONN_HEALTH_CHECKS': True,
  ```

---

## 4. Checklist Priorizado Antes de Pasar a Producción

1. **[Obligatorio]** Proteger con `IsAuthenticated` / `IsAdminUser` los endpoints `sync/push/`, `sync/pull/`, `usuarios/` y deshabilitar o restringir `pin-recovery/`.
2. **[Obligatorio]** Eliminar el fallback permisivo en `Base64ImageField` y validar imágenes reales con `Pillow`.
3. **[Obligatorio]** Quitar `'pin'` de las respuestas JSON de recuperación de clave y agregar `throttle_scope` a `VerifyWorkerView` y `ChangeEmailView`.
4. **[Obligatorio]** Configurar `.env` de producción con `DJANGO_DEBUG=False`, `DJANGO_SECRET_KEY` segura, `DJANGO_ALLOWED_HOSTS` estricto y usuario MySQL dedicado (sin `root/123456`).
5. **[Obligatorio]** Reemplazar `manage.py runserver` por **Gunicorn + WhiteNoise/Nginx**, activar Redis para caché/throttling y habilitar `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` / HSTS.
6. **[Recomendado]** Aplicar `in_bulk()`, `select_related()`, tope en `since` y `CONN_MAX_AGE` para evitar cuellos de botella bajo concurrencia real en faena.
