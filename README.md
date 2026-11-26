# AUDIO_RESUM

Aplicación de escritorio (macOS) para transcribir audios con Whisper, clasificar cada
tramo con IA (relevante, contextual o redundante) y decidir dónde cortar, viendo y
escuchando la forma de onda.

## Funciones

- **Transcripción local** con Whisper acelerado en Apple Silicon (MLX).
- **Análisis con IA** del audio completo: lo agrupa en bloques de sentido completo y
  los clasifica. Con duración objetivo, propone qué bloques cortar para llegar a ella.
- **Sugerencias de edición**: punto de inicio, momentos de mayor impacto y tramos
  prescindibles, con el tiempo que ahorran.
- **Forma de onda interactiva** coloreada por clasificación, con reproductor:
  seleccionar un tramo, escucharlo y **probar el corte** antes de hacerlo.
- **Tabla de segmentos** con filtros por clasificación y por sugerencia, y búsqueda
  (sin distinguir acentos).
- **Historial** en SQLite, reporte HTML imprimible y exportación a Markdown o texto plano.

## Requisitos

- macOS con Apple Silicon (Whisper MLX)
- Python 3.10 o superior
- ffmpeg (incluye `ffplay`, usado para la forma de onda y la reproducción):
  ```bash
  brew install ffmpeg
  ```

## Instalación

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 gui.py
```

## Modelos de IA

Elige el modelo en **Modelo LLM**. Opciones:

| Opción | Qué necesita |
|---|---|
| **Claude con tu cuenta** (Sonnet / Opus / Haiku) | [Claude Code](https://claude.com/claude-code) instalado e iniciada la sesión (`claude` en la Terminal). No usa API key. |
| **Claude, OpenAI o Gemini por API** (modelos con «· API») | Una API key, agregada en **⚙ Proveedores y API keys**. |
| **AWS Bedrock** | Credenciales de AWS, en **⚙ Proveedores y API keys → AWS Bedrock…** |
| **Modelos locales** | [Ollama](https://ollama.com) o LM Studio en la misma Mac. |

### Dónde se guardan las claves

Las API keys y las credenciales de AWS se guardan en el **Llavero de macOS**
(servicio `AUDIO_RESUM`), nunca en archivos del proyecto. Se pueden ver o borrar desde
la app *Acceso a Llaveros*. Fuera de macOS se usa un archivo con permisos `600` en la
carpeta de soporte de la app, fuera del repositorio.

Variables de entorno opcionales: `CLOUD_API_BASE_URL` y `CLOUD_API_KEY` (API compatible
con OpenAI), `LM_STUDIO_BASE_URL`, `CLAUDE_CLI_PATH`.

## Datos locales (no se suben al repositorio)

Todo esto se genera en la carpeta del proyecto y está en `.gitignore`:

- `audio_resum.db`: transcripciones, clasificaciones e historial
- `claude_logs/`: cada pedido y respuesta de la IA, para revisión
- `.waveform_cache/`: formas de onda ya calculadas
- los archivos de audio y video

## Tests

```bash
python3 test_pipeline.py
```

## Estructura

```
gui.py                          Interfaz (Tkinter)
waveform.py                     Forma de onda y reproductor (ffmpeg / ffplay)
suggestions.py                  Punto de inicio, impacto y prescindibles
providers.py                    API keys en el Llavero y modelos de cada proveedor
main.py                         Orquestador del proceso
db.py, schema.sql               SQLite
services/whisper/               Transcripción (MLX Whisper)
services/llm/llm_service.py     Clasificación y edición con IA
services/llm/api_providers.py   Llamadas a Claude (SDK oficial), OpenAI y Gemini
```

## Seguridad

Para reportar una vulnerabilidad, consulta [SECURITY.md](SECURITY.md).

## Licencia

Copyright 2026 Eduardo Zepeda. Distribuido bajo la [Licencia Apache 2.0](LICENSE):
puedes usar, modificar y distribuir este proyecto libremente, también con fines
comerciales, siempre que conserves el aviso de autoría del archivo [NOTICE](NOTICE)
e indiques los cambios que hiciste.
