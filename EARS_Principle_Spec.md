# 🎧 AUDIO_RESUM — Especificación Técnica (SDD)

## Goal

Aplicación de escritorio para transcribir audios con Whisper, clasificar segmentos por relevancia usando IA (Gemma 4 via Ollama), y almacenar resultados en SQLite.

---

## 1. Principios EARS

### Extract (Captura de Audio y Texto)
- **Tool:** Whisper (openai-whisper)
- **Backend actual:** CPU (fallback forzado por compatibilidad MPS)
- **Input:** Archivo de audio (`.mp3`, `.wav`, `.m4a`, `.ogg`, `.flac`, `.aac`, `.wma`, `.webm`)
- **Output:** Lista de segmentos con `start_time`, `end_time`, `text`
- **Estado:** ✅ Implementado

### Analyze (Interpretación Contextual)
- **Tool:** Gemma 4 via Ollama (`gemma4:latest`) o Cloud API
- **Input:** Segmentos del Extract + contexto completo del transcript
- **Output:** Segmentos aumentados con `classification`, `llm_confidence`, `llm_reasoning`
- **Fallback:** Clasificación heurística por palabras de relleno si LLM no responde
- **Timeout:** 900s por llamada
- **Modo normal (single-shot):** Un solo prompt con PASO 1 (análisis contexto + relaciones) y PASO 2 (clasificación). Prompt mejorado con análisis explícito de relaciones entre segmentos vecinos.
- **Modo profundo (two-phase):** Fase 1 separada extrae estructura narrativa, tema central y argumentos clave (JSON estructurado). Fase 2 clasifica segmentos usando ese análisis como guía. Toggle 🔬 Profundo en GUI.
- **Estado:** ✅ Implementado (ambos modos)

### Refine (Filtrado y Selección)
- **Proceso:** Filtra segmentos `RELEVANT`, calcula estadísticas de `REDUNDANT`/`CONTEXTUAL`, genera resumen
- **Recorte por objetivo:** Algoritmo que elimina primero `REDUNDANT` (por confianza descendente), luego `CONTEXTUAL` si es necesario, con tolerancia de 0.5s
- **Estado:** ✅ Implementado

### Synthesize (Persistencia y Salida)
- **Tool:** SQLite (reemplazo de PostgreSQL original por simplicidad local)
- **Tablas:** `recordings` (metadatos), `segments` (clasificación)
- **Output:** Tabla coloreada en GUI + estadísticas + reporte HTML
- **Estado:** ✅ Implementado

---

## 2. Arquitectura del Sistema

```
┌──────────┐    ┌──────────┐    ┌──────────┐    ┌──────────┐
│   GUI    │───▶│  main.py │───▶│ Whisper  │───▶│  SQLite  │
│ (tkinter)│    │  (pipe)  │    │ (CPU)    │    │  (local) │
│ ☁️/💻    │    └──────────┘    └──────────┘    └──────────┘
└────┬─────┘          │
     │                ▼
     │          ┌──────────────────────┐
     │          │   LLM Service        │
     │          │  ┌────────────────┐   │
     │          │  │ 💻 Local Ollama │   │
     │          │  │ ☁️ Cloud API   │   │
     │          │  └────────────────┘   │
     │          └──────────────────────┘
     ▼
┌──────────┐
│ Reprod.  │
│(pygame)  │
│ +timeline│
└──────────┘
```

---

## 3. Decisiones Técnicas (Registro de Cambios)

| Fecha | Decisión | Motivo |
|---|---|---|
| 2026-06-28 | SQLite en lugar de PostgreSQL | App local sin servidor |
| 2026-06-28 | tkinter + tkinterdnd2 para GUI | Interfaz nativa con drag & drop |
| 2026-06-28 | CPU para Whisper en lugar de MPS | Whisper 20250625 usa `.double()` internamente, incompatible con MPS |
| 2026-06-28 | `gemma4:latest` como LLM por defecto | Modelo local del usuario (9.6 GB) |
| 2026-06-28 | Hilo separado para pipeline | Evita congelar la GUI durante procesamiento largo |
| 2026-06-28 | Spinner animado + contador de tiempo | Feedback visual durante operaciones largas (>5 min) |
| 2026-06-28 | Análisis de contexto completo previo a clasificación | Mejora precisión de segmentación relevant/redundant |
| 2026-06-29 | Filtros por clasificación en resultados | Navegación rápida por tipo de segmento |
| 2026-06-29 | Objetivo de duración + recorte automático | Permite al usuario definir duración deseada |
| 2026-06-29 | Reproductor pygame con timeline visual | Escuchar segmentos etiquetados directamente |
| 2026-06-29 | Cancelación de pipeline | El usuario puede abortar procesamiento en curso |
| 2026-06-29 | Timeout en llamada Ollama (300s → 900s) | Evita que el pipeline se cuelgue; modelos grandes como phi4 necesitan más tiempo |
| 2026-06-29 | Validación de entrada en duración objetivo | Evita crash por texto no numérico |
| 2026-06-29 | Botón ↻ para refrescar lista de modelos Ollama | Usuario puede actualizar tras `ollama pull` sin reiniciar la app |
| 2026-06-29 | Auto-descarga de modelo faltante en primer uso | Ahorra paso manual; timeout 120s, fallback heurístico si falla |
| 2026-06-29 | Verificación preventiva de modelo antes de chat (`_ensure_model_available`) | Evita 404 innecesario; intenta pull proactivamente |
| 2026-06-29 | Método `_call_llm()` extraído | Elimina lógica duplicada de chat + parse en ruta de fallback 404 |
| 2026-06-29 | Distinción visual modelos cloud vs locales en UI | Dropdown muestra `☁️ modelo` (nube) y `💻 modelo` (local); label indicador dinámico al seleccionar |
| 2026-06-29 | `CLOUD_MODELS` como conjunto conocido de modelos cloud | Separa modelos instalables (Ollama pull) de modelos cloud (API externa); el pipeline filtra display→real name |
| 2026-06-29 | Llamada a modelos cloud vía API OpenAI-compatible | Cloud models usan `CLOUD_API_BASE_URL` + `CLOUD_API_KEY` (env vars); evitan `ollama.pull()` y usan httpx |
| 2026-06-29 | Caché separada: transcripción cruda vs clasificación | Whisper guarda con classification='PENDING'; LLM actualiza la misma fila; `get_transcription()` obtiene segmentos sin clasificar para re-análisis |
| 2026-06-29 | Re-análisis con transcripción cacheada | Si el archivo ya fue transcrito, pregunta si re-usar transcripción + re-ejecutar LLM, evitando Whisper |
| 2026-06-29 | Mejora algoritmo de recorte (`compute_cut_recommendations`) | 5 fases: REDUNDANT→CONTEXTUAL→RELEVANT(baja confianza)→best-fit→overshoot mínimo. Shortfall máximo bajó de ~18 min a ~0.4 min |
| 2026-06-29 | Rediseño UI modern-minimalist | Ventana 960×720 → 1280×820, controles reorganizados en 3 filas (archivo/modelos/botones), header 68→48px, drop zone 110→72px, timeline 48→40px. Paleta refinada (ACCENT #1E88E5, SURFACE #f8f9fc, BORDER #dee2e6) |
| 2026-06-29 | Barra de resumen integrada en card de resultados | Reemplaza frame independiente por banner inline dentro de `res_card`; usa StringVar para evitar widgets huérfanos |
| 2026-06-29 | Columnas de resultados rebalanceadas | Time 100px, Text 520px (stretch), Classification 120px, Confidence 85px, Reasoning 280px. Treeview rowheight 30, font 9pt |
| 2026-06-29 | Header más compacto con borde inferior | Altura 48px, borde #002171 2px, tagline en #90caf9 |
| 2026-06-29 | Eliminación de constantes no usadas | `CARD_BORDER` eliminado del palette |
| 2026-06-29 | Exportar transcripción raw a .md | `raw_segments` snapshot antes de clasificación LLM; botón "📄 Exportar" que escribe .md con timestamps + texto puro (sin metadata de IA) |
| 2026-06-29 | Prompt LLM mejorado (español, estructura maestro-editor) | SYSTEM_PROMPT ahora incluye rol de editor experto + datos del proyecto (duración actual, objetivo, #segmentos); instrucciones detalladas en español con reglas estrictas de categorización. `classify_segments()` recibe `duration` y `target_minutes` para poblar el prompt |
| 2026-06-29 | Análisis explícito de relaciones entre segmentos en prompt | Prompt mejorado: "compara cada segmento con los que le preceden y siguen", evalúa función narrativa (introduce, desarrolla, transiciona, concluye, divaga). RELEVANT si "una línea argumental se rompe" |
| 2026-06-29 | Modo análisis profundo (two-phase) | Fase 1: `_analyze_context()` extrae tema central, argumentos, estructura narrativa, roles de segmentos en JSON. Fase 2: `_classify_two_phase()` usa ese análisis para clasificar. Toggle "🔬 Profundo" en GUI. `_llm_chat()` unificado para ollama/cloud |
| 2026-06-29 | Refactor `_call_ollama`/`_call_cloud` → `_llm_chat()` unificado | Elimina duplicación; ambos modos usan el mismo método con lista de mensajes |

---

## 4. Métricas de Rendimiento (M3 Max)

| Modelo Whisper | 30s audio | 35 min audio (estimado) |
|---|---|---|
| tiny | ~4s transcripción | ~4.7 min |
| base | ~8s (est.) | ~10 min |
| small | ~15s (est.) | ~17 min |

| Modelo LLM | 9 segmentos | 200 segmentos (est.) |
|---|---|---|
| gemma4:latest | ~27s | ~10 min |

**Tiempo total estimado para 35 min audio con tiny + gemma4:latest: ~15 min**

### Cuellos de botella
1. **Transcripción Whisper:** Limitado a fp32 por MPS bug. Potencial 2-3x más rápido con GPU.
2. **Clasificación LLM:** Depende de Ollama en CPU (~3s/segmento). Sin paralelización.

---

## 5. Estructura de Archivos

```
AUDIO_RESUM/
├── gui.py                          # Interfaz gráfica (tkinter + drag & drop + reproductor + timeline)
├── db.py                           # SQLite (transcripción + clasificación, WAL mode)
├── main.py                         # Orquestador del pipeline + algoritmo de recorte
├── services/
│   ├── whisper/whisper_service.py  # Transcripción con Whisper (CPU forzado)
│   └── llm/llm_service.py          # Clasificación con LLM (Ollama/Cloud API + fallback heurístico)
├── EARS_Principle_Spec.md          # Este documento
├── test_pipeline.py                # Tests unitarios
└── requirements.txt                # Dependencias
```

---

## 6. Análisis de Fiabilidad

| Aspecto | Estado | Mitigación |
|---|---|---|
| Fallo en carga de Whisper | ✅ | Capturado en try/except, retorna None |
| Fallo en transcripción | ✅ | Retorna lista vacía, pipeline aborta |
| Timeout en Ollama | ✅ | `ollama.Client(timeout=300)` + fallback heurístico |
| Parseo de JSON del LLM | ✅ | Regex para limpiar markdown + try/except json.loads |
| Entrada no numérica en duración objetivo | ✅ | try/except ValueError con messagebox |
| Cancelación por usuario | ✅ | Flag `cancel_check` revisado en cada etapa del pipeline |
| Cierre de app durante procesamiento | ✅ | Daemon thread no bloquea |
| pygame no instalado | ✅ | HAS_PYGAME=False, controles deshabilitados sin crash |

---

## 7. Pendientes / Mejoras Futuras

- [ ] Exportar resultados a PDF/TXT
- [ ] Resumen automático del contenido relevante (no solo clasificación)
- [ ] Soporte para arrastrar múltiples archivos en lote
- [ ] Progreso granular desde Whisper (barra interna)
- [ ] Modo oscuro
- [ ] Marcas de tiempo en la timeline
- [ ] Zoom en timeline para segmentos pequeños
- [ ] Chunking de contexto largo para LLM con ventana pequeña
- [ ] Agregar/editar modelos cloud personalizados desde la GUI
- [ ] UI para configurar CLOUD_API_BASE_URL y CLOUD_API_KEY desde la app
- [ ] Alternar MPS cuando Whisper publique fix para `.double()`
