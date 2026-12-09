"""
Suite de Pruebas de Carga y Concurrencia para la IA Multimodal (`POST /api/v1/ai/chat/`).

Evalúa cuántos mensajes concurrentes con imágenes (Base64) puede procesar el backend
junto a Ollama antes de que alguna respuesta supere el umbral de 20 segundos.

Ejecución recomendada:
    DB_ENGINE=sqlite3 .venv/bin/python manage.py test test.test_ai_load -v 2
"""

import base64
import io
import json
import os
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from django.contrib.auth.models import User
from django.test import LiveServerTestCase
from PIL import Image, ImageDraw
from rest_framework.authtoken.models import Token

from reports.ai_config import MODEL_NAME
from reports.services.ai_service import OLLAMA_BASE_URL

MAX_LATENCY_SECONDS = float(os.environ.get('AI_LOAD_MAX_LATENCY', '20.0'))
CONCURRENCY_STEPS = [1, 2, 4, 8, 12, 16, 20, 24, 30, 40]


def _ollama_disponible() -> bool:
    """Comprueba si Ollama responde y tiene el modelo configurado disponible."""
    try:
        with urllib.request.urlopen(f"{OLLAMA_BASE_URL}/api/tags", timeout=3) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            modelos = {m.get('name') for m in data.get('models', [])}
            return MODEL_NAME in modelos or f"{MODEL_NAME}:latest" in modelos
    except Exception:
        return False


def _generar_imagen_faena_b64(indice: int = 0) -> str:
    """Genera una fotografía JPEG sintética de 640x480 codificada en Data URL Base64."""
    img = Image.new('RGB', (640, 480), color=(40 + (indice * 17) % 120, 70, 95))
    draw = ImageDraw.Draw(img)
    draw.rectangle([80, 100, 560, 380], outline=(230, 180, 50), width=6)
    draw.ellipse([260, 170, 380, 290], fill=(210, 80, 40))

    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=85)
    b64 = base64.b64encode(buf.getvalue()).decode('ascii')
    return f"data:image/jpeg;base64,{b64}"


class AILoadAndConcurrencyTests(LiveServerTestCase):
    """Mide la capacidad de concurrencia con imágenes en `/api/v1/ai/chat/` bajo umbral de 20s."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not _ollama_disponible():
            raise cls.skipTest(
                cls,
                f"Ollama en {OLLAMA_BASE_URL} no disponible o falta el modelo '{MODEL_NAME}'.",
            )

    def setUp(self):
        self.user = User.objects.create_user(username='10482', password='pin')
        self.token, _ = Token.objects.get_or_create(user=self.user)
        self.chat_url = f"{self.live_server_url}/api/v1/ai/chat/"

    def _enviar_mensaje_con_imagen(self, indice: int, imagen_b64: str) -> dict:
        payload = json.dumps({
            'message': f'Inspección #{indice}: indica brevemente en 1 línea si hay riesgo visible.',
            'image_base64': imagen_b64,
        }).encode('utf-8')
        req = urllib.request.Request(
            url=self.chat_url,
            data=payload,
            headers={
                'Content-Type': 'application/json',
                'Authorization': f'Token {self.token.key}',
            },
            method='POST',
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                body = json.loads(resp.read().decode('utf-8'))
                return {
                    'idx': indice,
                    'status': resp.status,
                    'elapsed': time.monotonic() - t0,
                    'ok': resp.status == 200 and bool(body.get('message')),
                    'error': None,
                }
        except urllib.error.HTTPError as exc:
            return {
                'idx': indice,
                'status': exc.code,
                'elapsed': time.monotonic() - t0,
                'ok': False,
                'error': exc.read().decode('utf-8', errors='replace'),
            }
        except Exception as exc:
            return {
                'idx': indice,
                'status': 0,
                'elapsed': time.monotonic() - t0,
                'ok': False,
                'error': str(exc),
            }

    def test_capacidad_concurrente_imagenes_bajo_20_segundos(self):
        """
        Escala la cantidad de peticiones simultáneas con imagen hasta superar 20s por respuesta
        e informa el máximo de mensajes concurrentes soportados dentro del umbral.
        """
        # Warmup para medir capacidad real en caliente (modelo ya cargado en VRAM)
        warmup_img = _generar_imagen_faena_b64(0)
        warmup = self._enviar_mensaje_con_imagen(0, warmup_img)
        self.assertTrue(warmup['ok'], f"Falló el warmup de IA: {warmup}")
        print(
            f"\n[AI_LOAD_WARMUP] modelo={MODEL_NAME} | "
            f"warmup={warmup['elapsed']:.2f}s | umbral={MAX_LATENCY_SECONDS:.1f}s"
        )

        imagenes = [_generar_imagen_faena_b64(i) for i in range(max(CONCURRENCY_STEPS))]
        max_concurrentes_ok = 0
        primer_quiebre = None

        for nivel in CONCURRENCY_STEPS:
            t_lote = time.monotonic()
            resultados = []
            with ThreadPoolExecutor(max_workers=nivel) as pool:
                futuros = [
                    pool.submit(self._enviar_mensaje_con_imagen, i, imagenes[i])
                    for i in range(nivel)
                ]
                for fut in as_completed(futuros):
                    resultados.append(fut.result())

            duracion_lote = time.monotonic() - t_lote
            latencias = sorted(r['elapsed'] for r in resultados)
            fallos = [r for r in resultados if not r['ok']]
            min_t = latencias[0]
            avg_t = sum(latencias) / len(latencias)
            max_t = latencias[-1]
            p95_idx = min(len(latencias) - 1, int(0.95 * (len(latencias) - 1)))
            p95_t = latencias[p95_idx]

            dentro_umbral = (not fallos) and (max_t <= MAX_LATENCY_SECONDS)
            estado = 'OK' if dentro_umbral else 'EXCEDIDO'
            print(
                f"[AI_LOAD_RESULT] concurrencia={nivel:>2} | estado={estado:<8} | "
                f"lote={duracion_lote:.2f}s | min={min_t:.2f}s | avg={avg_t:.2f}s | "
                f"p95={p95_t:.2f}s | max={max_t:.2f}s | fallos={len(fallos)}"
            )

            if dentro_umbral:
                max_concurrentes_ok = nivel
            else:
                primer_quiebre = (nivel, max_t, len(fallos))
                break

        print(
            f"[AI_LOAD_SUMMARY] Máximo soportado bajo {MAX_LATENCY_SECONDS:.1f}s: "
            f"{max_concurrentes_ok} mensajes simultáneos con imagen"
            + (
                f" (primer quiebre en {primer_quiebre[0]} simultáneos: "
                f"max={primer_quiebre[1]:.2f}s, fallos={primer_quiebre[2]})"
                if primer_quiebre
                else " (superó todos los niveles configurados)"
            )
        )

        self.assertGreaterEqual(
            max_concurrentes_ok,
            1,
            "Ni siquiera 1 petición con imagen en caliente respondió bajo 20 segundos.",
        )
