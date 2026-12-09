"""
Controladores de IA Multimodal y Streaming SSE hacia el Frontend.

Endpoints expuestos:
- `GET /api/v1/ai/events/`: Stream Server-Sent Events (SSE) para recibir en tiempo real
  los resultados del análisis de fotografías apenas terminan en el servidor.
- `POST /api/v1/ai/analizar/`: Dispara manualmente el análisis IA de un reporte existente
  con una pregunta personalizada (modo asíncrono con notificación SSE o síncrono).
"""

import json
import queue

from django.http import StreamingHttpResponse
from django.views import View
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from reports.ai_config import AI_CHAT_MAX_MESSAGE_LENGTH, AI_MAX_CONCURRENT_REQUESTS, MODEL_NAME
from reports.models import Reporte
from reports.services.ai_service import (
    acquire_ai_slot,
    analizar_imagen_con_ia,
    chatear_con_ia,
    desuscribir_eventos_ia,
    encolar_analisis_reporte,
    publicar_evento_ia,
    release_ai_slot,
    suscribir_eventos_ia,
)


def _format_sse(event_name: str, data: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class ReporteAISSEView(View):
    """
    GET /api/v1/ai/events/

    Mantiene una conexión Server-Sent Events (SSE) abierta para empujar al frontend
    los mensajes generados por la IA fuera del ciclo normal de petición/respuesta.
    """

    def get(self, request):
        def event_stream():
            client_queue = suscribir_eventos_ia()
            try:
                yield _format_sse('connected', {'modelo': MODEL_NAME})
                while True:
                    try:
                        payload = client_queue.get(timeout=20)
                        yield _format_sse('analisis_ia', payload)
                    except queue.Empty:
                        yield ': keepalive\n\n'
            finally:
                desuscribir_eventos_ia(client_queue)

        response = StreamingHttpResponse(event_stream(), content_type='text/event-stream')
        response['Cache-Control'] = 'no-cache'
        response['X-Accel-Buffering'] = 'no'
        return response


class AnalizarReporteAIView(APIView):
    """
    POST /api/v1/ai/analizar/

    Permite solicitar el análisis de la fotografía de un reporte con una pregunta opcional.
    Body JSON:
      - reporte_id (int, opcional si se envía reporte_uuid)
      - reporte_uuid (str, opcional)
      - pregunta (str, opcional)
      - sync (bool, opcional, default False)
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        reporte_id = request.data.get('reporte_id')
        reporte_uuid = request.data.get('reporte_uuid')
        pregunta = request.data.get('pregunta')
        sync_mode = bool(request.data.get('sync', False))

        reporte = None
        if reporte_id:
            reporte = Reporte.objects.filter(id=reporte_id).first()
        elif reporte_uuid:
            reporte = Reporte.objects.filter(uuid=reporte_uuid).first()

        if not reporte:
            return Response(
                {'detail': 'Reporte no encontrado.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not reporte.fotografia:
            return Response(
                {'detail': 'El reporte no tiene fotografía adjunta.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if sync_mode:
            if not acquire_ai_slot():
                return Response(
                    {
                        'detail': (
                            f'El servicio de IA alcanzó el límite de {AI_MAX_CONCURRENT_REQUESTS} '
                            'solicitudes simultáneas. Intenta nuevamente en unos segundos.'
                        )
                    },
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            reporte.analisis_estado = 'procesando'
            reporte.save(update_fields=['analisis_estado', 'updated_at'])
            try:
                resultado = analizar_imagen_con_ia(reporte.fotografia.path, pregunta=pregunta)
                reporte.analisis_ia = resultado
                reporte.analisis_estado = 'completado'
                reporte.save(update_fields=['analisis_ia', 'analisis_estado', 'updated_at'])
                payload = {
                    'type': 'reporte_analisis_ia',
                    'reporte_id': reporte.id,
                    'reporte_uuid': str(reporte.uuid),
                    'titulo': reporte.titulo,
                    'analisis_estado': reporte.analisis_estado,
                    'analisis_ia': reporte.analisis_ia,
                    'modelo': MODEL_NAME,
                }
                publicar_evento_ia(payload)
                return Response(payload, status=status.HTTP_200_OK)
            except Exception as exc:
                reporte.analisis_estado = 'error'
                reporte.save(update_fields=['analisis_estado', 'updated_at'])
                return Response(
                    {'detail': f'Error ejecutando análisis IA: {exc}'},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
            finally:
                release_ai_slot()

        encolar_analisis_reporte(reporte.id, pregunta=pregunta)
        return Response(
            {
                'status': 'encolado',
                'reporte_id': reporte.id,
                'reporte_uuid': str(reporte.uuid),
                'modelo': MODEL_NAME,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class ChatAIView(APIView):
    """
    POST /api/v1/ai/chat/

    Recibe un mensaje del usuario (y un historial opcional), lo envía a Ollama
    y retorna la respuesta generada en forma de mensaje para Seekie.
    Body JSON:
      - message (str, requerido; también acepta 'mensaje')
      - history (list[dict], opcional): [{role: 'user'|'assistant', content: str}]
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        raw_message = request.data.get('message')
        if raw_message is None:
            raw_message = request.data.get('mensaje')

        raw_image = (
            request.data.get('image_base64')
            or request.data.get('fotografia_base64')
            or request.data.get('image')
        )

        has_text = isinstance(raw_message, str) and bool(raw_message.strip())
        has_image = isinstance(raw_image, str) and bool(raw_image.strip())

        if not has_text and not has_image:
            return Response(
                {'detail': 'Debes enviar un mensaje de texto o una fotografía.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if raw_message is not None and not isinstance(raw_message, str):
            return Response(
                {'detail': 'El campo message debe ser texto.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if isinstance(raw_message, str) and len(raw_message.strip()) > AI_CHAT_MAX_MESSAGE_LENGTH:
            return Response(
                {
                    'detail': (
                        f'El mensaje supera el límite máximo permitido de '
                        f'{AI_CHAT_MAX_MESSAGE_LENGTH} caracteres.'
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        history = request.data.get('history')
        if history is not None and not isinstance(history, list):
            return Response(
                {'detail': 'El campo history debe ser una lista de mensajes.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        imagen_bytes = None
        if has_image:
            from reports.serializers.common import Base64ImageField
            from rest_framework.exceptions import ValidationError as DRFValidationError
            try:
                content_file = Base64ImageField().to_internal_value(raw_image)
                imagen_bytes = content_file.read() if content_file else None
            except DRFValidationError as exc:
                return Response(
                    {'detail': str(exc.detail[0]) if isinstance(exc.detail, list) else str(exc.detail)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        if not acquire_ai_slot():
            return Response(
                {
                    'detail': (
                        f'El servicio de IA alcanzó el límite de {AI_MAX_CONCURRENT_REQUESTS} '
                        'solicitudes simultáneas. Intenta nuevamente en unos segundos.'
                    )
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        try:
            respuesta = chatear_con_ia(
                mensaje=raw_message or '',
                historial=history,
                imagen_bytes=imagen_bytes,
            )
        except Exception as exc:
            return Response(
                {'detail': f'Error comunicándose con Ollama: {exc}'},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        finally:
            release_ai_slot()

        return Response(
            {
                'message': respuesta,
                'reply': respuesta,
                'modelo': MODEL_NAME,
            },
            status=status.HTTP_200_OK,
        )
