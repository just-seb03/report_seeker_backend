"""Configuración auxiliar del modelo de IA multimodal para análisis de imágenes."""

import os

# Opciones locales recomendadas en Ollama:
# - "gemma3:4b"           -> Recomendado para GPU de 8 GB VRAM (~3.4 GB, 100% GPU)
# - "qwen2.5vl:3b"        -> Alternativa compacta (~3.2 GB)
# - "llama3.2-vision:11b" -> Recomendado para equipo con 12+ GB de VRAM (~7.9 GB)
MODEL_NAME = "gemma3:4b"

# Límite de solicitudes simultáneas de IA:
# 4 peticiones concurrentes medidas bajo 20s en test.test_ai_load + 5 de umbral de margen = 9
AI_CONCURRENCY_BASE = 4
AI_CONCURRENCY_MARGIN = 5
AI_MAX_CONCURRENT_REQUESTS = int(
    os.environ.get('AI_MAX_CONCURRENT_REQUESTS', str(AI_CONCURRENCY_BASE + AI_CONCURRENCY_MARGIN))
)

# Longitud máxima permitida para mensajes enviados al chat de Seekie
AI_CHAT_MAX_MESSAGE_LENGTH = 524
