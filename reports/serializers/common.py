"""
Serializadores y campos comunes reutilizables con validación de seguridad.

Este módulo provee campos y transformadores de datos compartidos entre múltiples serializadores:
- `Base64ImageField`: Campo personalizado de DRF que decodifica cadenas Base64 o Data URIs
  provenientes de la cámara o galería del móvil y las convierte en archivos binarios de Django.

Dónde se utiliza:
- En `reports/serializers/reportes.py`: Utilizado por `ReportePushItemSerializer` para recibir
  y validar las fotografías de incidencias capturadas en faena durante la sincronización por lotes (`sync/push`).
"""

import base64
import io
import uuid
from typing import Optional
from django.core.files.base import ContentFile
from PIL import Image
from rest_framework import serializers

# Tamaño máximo permitido para cadenas Base64: 10 MB (~7.5 MB binario desensamblado).
# Previene el agotamiento de memoria RAM en el servidor ante subidas excesivas o maliciosas.
MAX_BASE64_PAYLOAD_BYTES = 10 * 1024 * 1024

# Firmas binarias (Magic Numbers) de formatos de imagen permitidos
MAGIC_NUMBERS = {
    'png': b'\x89PNG\r\n\x1a\n',
    'jpeg': b'\xff\xd8\xff',
    'webp_riff': b'RIFF',
}


class Base64ImageField(serializers.Field):
    """
    Campo personalizado de DRF para decodificar de forma segura imágenes Base64.
    
    Protecciones implementadas:
    1. Límite de tamaño estricto en el payload de entrada (máx. 10 MB) para prevenir
       agotamiento de memoria (OOM DoS) en el servidor.
    2. Inspección de encabezados binarios (Magic Numbers) para asegurar que los
       bytes recibidos correspondan a formatos de imagen válidos (PNG, JPEG, WebP)
       y rechazar scripts o ejecutables disfrazados.
    
    Dónde se utiliza:
    - En la recepción de fotos tomadas con la cámara del dispositivo móvil
      al crear o actualizar un reporte de incidencia.
    """

    def to_internal_value(self, data) -> Optional[ContentFile]:
        """
        Convierte y valida una cadena Base64 recibida en un archivo binario `ContentFile`.

        Args:
            data: Cadena Base64 o Data URI de la fotografía.

        Returns:
            Optional[ContentFile]: Archivo sanitizado listo para persistir en disco.

        Raises:
            serializers.ValidationError: Si el formato excede el tamaño límite,
            está corrupto o no corresponde a una imagen válida.
        """
        if not data:
            return None

        if not isinstance(data, str):
            raise serializers.ValidationError("El formato de la imagen debe ser un string Base64.")

        # 1. Validación temprana de longitud máxima de la cadena para proteger la memoria
        if len(data) > MAX_BASE64_PAYLOAD_BYTES:
            raise serializers.ValidationError(
                "La fotografía enviada excede el límite máximo permitido de 10 MB."
            )

        ext = 'webp'
        if 'base64,' in data:
            header, base64_data = data.split('base64,', 1)
            if 'image/webp' in header:
                ext = 'webp'
            elif 'image/png' in header:
                ext = 'png'
            elif 'image/jpeg' in header or 'image/jpg' in header:
                ext = 'jpg'
        else:
            base64_data = data

        # 2. Decodificación controlada con validación estricta del alfabeto Base64
        try:
            decoded_bytes = base64.b64decode(base64_data, validate=True)
            if not decoded_bytes:
                raise ValueError("Bytes vacíos")
        except Exception:
            raise serializers.ValidationError("Cadena Base64 inválida o corrupta.")

        # 3. Validación de contenido binario real (Magic Bytes)
        es_valido = False
        if decoded_bytes.startswith(MAGIC_NUMBERS['png']):
            es_valido = True
            ext = 'png'
        elif decoded_bytes.startswith(MAGIC_NUMBERS['jpeg']):
            es_valido = True
            ext = 'jpg'
        elif decoded_bytes.startswith(MAGIC_NUMBERS['webp_riff']) and b'WEBP' in decoded_bytes[:16]:
            es_valido = True
            ext = 'webp'

        if not es_valido:
            raise serializers.ValidationError(
                "El archivo subido no corresponde a un formato de imagen permitido (PNG, JPEG, WebP)."
            )

        try:
            with Image.open(io.BytesIO(decoded_bytes)) as img:
                img.verify()
        except Exception:
            raise serializers.ValidationError(
                "El archivo subido no contiene una imagen válida o está corrupto."
            )

        filename = f"foto_{uuid.uuid4().hex[:10]}.{ext}"
        return ContentFile(decoded_bytes, name=filename)

    def to_representation(self, value) -> Optional[str]:
        """
        Genera la URL pública absoluta o relativa del archivo para consumo móvil.
        """
        if not value:
            return None
        request = self.context.get('request')
        if request and hasattr(value, 'url'):
            return request.build_absolute_uri(value.url)
        return getattr(value, 'url', None)

