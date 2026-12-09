"""Configuración auxiliar del modelo de IA multimodal para análisis de imágenes."""

# Opciones locales recomendadas en Ollama:
# - "gemma3:4b"           -> Recomendado para GPU de 8 GB VRAM (~3.4 GB, 100% GPU)
# - "qwen2.5vl:3b"        -> Alternativa compacta (~3.2 GB)
# - "llama3.2-vision:11b" -> Recomendado para equipo con 12+ GB de VRAM (~7.9 GB)
MODEL_NAME = "gemma3:4b"
