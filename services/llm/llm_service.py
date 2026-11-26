import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import List, Dict, Optional

LLM_TIMEOUT = 900
API_MODEL_TYPES = ("anthropic_api", "openai_api", "gemini_api")   # modelos por API key

CLOUD_API_BASE_URL = os.environ.get(
    "CLOUD_API_BASE_URL",
    "https://api.together.xyz/v1",
)
CLOUD_API_KEY = os.environ.get("CLOUD_API_KEY", "")

LM_STUDIO_BASE_URL = os.environ.get("LM_STUDIO_BASE_URL", "http://127.0.0.1:1234")

BEDROCK_REGION = os.environ.get("AWS_REGION", "us-east-1")

try:
    import ollama
    HAS_OLLAMA = True
except ImportError:
    HAS_OLLAMA = False

try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

try:
    import boto3
    HAS_BOTO3 = True
except ImportError:
    HAS_BOTO3 = False


SYSTEM_PROMPT = """Eres un editor de contenido experto y productor audiovisual. Tu tarea es analizar una transcripción y clasificar cada segmento según su importancia para decidir qué se puede recortar y qué debe conservarse.

DATOS DEL PROYECTO:
- Duración actual del audio: {actual_duration}
- Duración objetivo: {target_minutes} minutos
- Total de segmentos a clasificar: {num_segments}

INSTRUCCIONES — Sigue estos pasos:

PASO 1 — Lee todos los segmentos en orden para comprender el contexto completo:
Lee la transcripción completa para identificar el tema central, los argumentos principales y la estructura narrativa. Durante la lectura, presta atención a cómo se relaciona cada segmento con los que le preceden y siguen: ¿este segmento introduce un tema nuevo, desarrolla lo anterior, hace una transición, concluye una idea, o se desvía? Comprende la función de cada segmento dentro del flujo narrativo antes de clasificar.

PASO 2 — Clasifica cada segmento usando estas categorías. Sé crítico y objetivo: no todo el contenido es importante.

RELEVANT → Contenido medular que no puede eliminarse. Incluye: tesis principal, argumentos clave, datos críticos, conclusiones, decisiones, acción requerida, ideas que hacen avanzar el tema central. Si al quitar este segmento el mensaje principal se pierde o una línea argumental se rompe, es RELEVANT. Sé selectivo: solo lo estrictamente necesario.

CONTEXTUAL → Información de soporte útil pero prescindible si es necesario recortar. Incluye: introducciones, transiciones, antecedentes, ejemplos ilustrativos, anécdotas breves, reformulaciones, aclaraciones, contextos históricos. Ayuda a la comprensión pero no es crítica.

REDUNDANT → Contenido eliminable sin pérdida de significado. Incluye: relleno, muletillas, repeticiones, divagaciones, titubeos, autocorrecciones, saludos prolongados, anuncios administrativos, ejemplos excesivos, frases que no aportan información nueva, desviaciones del tema central. Sé minucioso: busca activamente contenido prescindible.

REGLAS DE SALIDA:
1. Responde ÚNICAMENTE con un array JSON válido. Sin markdown, sin bloques de código, sin explicaciones adicionales.
2. Cada objeto del array debe tener exactamente: "index" (int), "classification" (string: RELEVANT|CONTEXTUAL|REDUNDANT), "confidence" (float 0-1), "reasoning" (string).
3. Reasoning debe ser muy conciso (máximo 12 palabras) en español, explicando por qué asignaste esa categoría.
4. Sé crítico con RELEVANT: solo marca como relevante si es indispensable. Prefiere CONTEXTUAL o REDUNDANT ante la duda.
5. Ajusta la confianza según tu certeza: 0.9+ para clasificaciones obvias, 0.6-0.8 para casos dudosos.
6. Distribuye las categorías de forma natural. No fuerces una mayoría de RELEVANT."""

CONTEXT_ANALYSIS_PROMPT = """Eres un editor de contenido experto y productor audiovisual. Tu tarea es analizar una transcripción y extraer su estructura narrativa y temática.

DATOS DEL PROYECTO:
- Duración actual del audio: {actual_duration}
- Duración objetivo: {target_minutes} minutos
- Total de segmentos: {num_segments}

INSTRUCCIONES:
Lee la transcripción completa y extrae la siguiente información en formato JSON. Sé conciso y preciso.

1. main_topic (string): El tema central o tesis principal de la transcripción en una oración.
2. key_arguments (array de strings): Los 3-5 argumentos o ideas principales que desarrolla el contenido.
3. narrative_structure (string): Describe brevemente la estructura narrativa (ej. "introducción → desarrollo de 3 puntos → conclusión", "entrevista: preguntas y respuestas", "charla técnica: problema → solución → beneficios").
4. recurring_themes (array de strings): Temas recurrentes o conceptos que aparecen múltiples veces.
5. segment_roles (string): Describe brevemente los roles típicos que cumplen los segmentos en esta transcripción (ej. "cada segmento desarrolla un sub-punto del argumento principal", "alternan entre pregunta del entrevistador y respuesta del invitado", "mezcla de explicación técnica con ejemplos prácticos").

Responde ÚNICAMENTE con un objeto JSON válido. Sin markdown, sin bloques de código, sin explicaciones adicionales."""

CLASSIFICATION_PROMPT = """Eres un editor de contenido experto y productor audiovisual. Utilizarás un análisis de contexto previamente generado para clasificar cada segmento de la transcripción.

DATOS DEL PROYECTO:
- Duración actual del audio: {actual_duration}
- Duración objetivo: {target_minutes} minutos
- Total de segmentos a clasificar: {num_segments}

ANÁLISIS DE CONTEXTO PREVIO:
{topic_analysis}

INSTRUCCIONES:

Usa el análisis de contexto anterior como guía. Cada segmento debe clasificarse considerando:
- Su relación con el tema central (main_topic)
- Su contribución a los argumentos clave (key_arguments)
- Su función dentro de la estructura narrativa
- Cómo se conecta con los segmentos vecinos (¿introduce, desarrolla, transiciona o divaga?)

Sé crítico: no forces mayoría de RELEVANT. Si un segmento no es indispensable, márcalo como CONTEXTUAL o REDUNDANT.

Categorías:

RELEVANT → Contenido medular que no puede eliminarse. Sé muy selectivo.

CONTEXTUAL → Información de soporte útil pero prescindible. Incluye: transiciones, antecedentes, ejemplos, reformulaciones.

REDUNDANT → Contenido eliminable sin pérdida de significado. Incluye: relleno, muletillas, repeticiones, divagaciones, desviaciones del tema central.

REGLAS DE SALIDA:
1. Responde ÚNICAMENTE con un array JSON válido. Sin markdown, sin bloques de código, sin explicaciones adicionales.
2. Cada objeto del array debe tener exactamente: "index" (int), "classification" (string: RELEVANT|CONTEXTUAL|REDUNDANT), "confidence" (float 0-1), "reasoning" (string).
3. Reasoning debe ser muy conciso (máximo 12 palabras) en español.
4. Sé crítico con RELEVANT: ante la duda, prefiere CONTEXTUAL.
5. Ajusta la confianza según tu certeza: 0.9+ para clasificaciones obvias, 0.6-0.8 para casos dudosos."""


def _fmt_dur(sec: float) -> str:
    m = int(sec // 60)
    s = int(sec % 60)
    return f"{m}min {s}s"


# ── Claude (vía Claude Code CLI, usa tu cuenta de Claude, sin API key) ─────────

CLAUDE_TIMEOUT = 600             # segundos por llamada (la edición completa va en una sola); luego se reintenta una vez


class ClaudeCancelled(Exception):
    """El usuario presionó Cancelar mientras Claude trabajaba."""


class ClaudeTimeout(RuntimeError):
    """Claude no respondió dentro de CLAUDE_TIMEOUT."""
CLAUDE_LOG_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "claude_logs",
)


def find_claude_cli() -> Optional[str]:
    """Ubica el ejecutable `claude`. Las apps de escritorio en macOS no siempre
    heredan el PATH de la terminal, así que también se buscan rutas típicas."""
    custom = os.environ.get("CLAUDE_CLI_PATH")
    if custom and os.path.exists(custom):
        return custom
    found = shutil.which("claude")
    if found:
        return found
    home = os.path.expanduser("~")
    for p in (
        os.path.join(home, ".local", "bin", "claude"),
        os.path.join(home, ".claude", "local", "claude"),
        "/opt/homebrew/bin/claude",
        "/usr/local/bin/claude",
        os.path.join(home, ".npm-global", "bin", "claude"),
    ):
        if os.path.exists(p):
            return p
    return None


CLAUDE_EDIT_PROMPT = """Eres un editor audiovisual experto. Vas a editar la transcripción de un audio para decidir qué se conserva y qué se recorta.

DATOS:
- Duración actual: {actual_duration}
- Segmentos: {num_segments} (índices 0 a {last_index})
{goal}

CÓMO TRABAJAR:
1. Lee la transcripción COMPLETA antes de decidir. Identifica el tema central, la estructura (apertura, desarrollo, ilustraciones, aplicación, cierre) y el hilo argumental.
2. Agrupa los segmentos en BLOQUES de sentido completo: una idea, una lectura, una anécdota, una explicación, una transición, un anuncio. Whisper corta las frases en pedazos; un bloque nunca debe empezar ni terminar a mitad de una frase. Lo normal son bloques de entre 3 y 40 segmentos.
3. Clasifica cada bloque:
   - RELEVANT: medular; si se quita, el mensaje principal se pierde o el argumento se rompe (tesis, puntos clave, textos centrales, conclusión, llamado final).
   - CONTEXTUAL: apoya y ayuda a entender, pero se puede quitar si hace falta tiempo (introducciones, ejemplos, ilustraciones, contexto, reformulaciones).
   - REDUNDANT: se quita sin perder nada (repeticiones, divagaciones, titubeos, autocorrecciones, relleno, anuncios administrativos, saludos largos).
4. Si hay duración objetivo, decide qué bloques cortar ("cortar": true) para llegar a ella:
   - Corta bloques COMPLETOS. Prefiere pocos cortes grandes y limpios a muchos cortes pequeños.
   - Orden de preferencia: REDUNDANT, luego CONTEXTUAL menos valioso. No cortes RELEVANT salvo que sea imposible llegar de otra forma.
   - El audio que queda debe escucharse natural: sin frases huérfanas, sin preguntas cuya respuesta se cortó, sin referencias a algo que ya no está, con transiciones que tengan sentido.
   - Conserva la apertura del tema y el cierre o conclusión.
   - Duración de un bloque = minuto de inicio del primer segmento del bloque SIGUIENTE − minuto de inicio de su primer segmento. Suma las duraciones de los bloques cortados para comprobar que llegas al objetivo.
5. Como editor, sugiere además (con o sin duración objetivo):
   - "inicio_sugerido": el segmento donde conviene que ARRANQUE la versión editada: donde realmente empieza el contenido, después de saludos, pruebas de sonido, anuncios o preámbulos. Debe ser el inicio de una frase y no dejar al oyente sin contexto.
   - "momentos_impacto": de 3 a 6 tramos de MAYOR IMPACTO: los que más enganchan, conmueven o se recuerdan (frases memorables, revelaciones, clímax, historias fuertes, llamado final). Útiles como clips o destacados: cada uno de 15 segundos a 2 minutos, que se entienda solo y empiece y termine en frase completa.
   - "prescindibles": los tramos que se pueden quitar sin afectar el mensaje (relleno, repeticiones, digresiones, anuncios, titubeos), ordenados en el tiempo. Pueden ser partes de un bloque.

FORMATO DE RESPUESTA (solo este JSON, sin texto antes ni después):
{{
  "tema_central": "una frase",
  "bloques": [
    {{"desde": 0, "hasta": 12, "clase": "CONTEXTUAL", "confianza": 0.8, "razon": "máximo 15 palabras, en español", "cortar": false}}
  ],
  "inicio_sugerido": {{"segmento": 13, "razon": "máximo 15 palabras"}},
  "momentos_impacto": [
    {{"desde": 120, "hasta": 131, "titulo": "máximo 8 palabras", "razon": "máximo 15 palabras"}}
  ],
  "prescindibles": [
    {{"desde": 2, "hasta": 9, "razon": "máximo 15 palabras"}}
  ]
}}

REGLAS DEL JSON:
- Los bloques van en orden y cubren TODOS los índices del 0 al {last_index}, sin huecos ni solapes ("desde" de un bloque = "hasta" del anterior + 1).
- "confianza" de 0 a 1 según tu certeza sobre la clasificación.
- No uses herramientas ni leas archivos: todo lo necesario está en este mensaje."""


def _fmt_clock(sec: float) -> str:
    sec = int(round(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class LLMClassificationService:
    def __init__(self, model_name: str = "gemma4:latest", model_type: str = "local"):
        self.model_name = model_name
        self.model_type = model_type
        self.cancel_check = None   # main.py lo asigna; se revisa mientras Claude trabaja
        self._wait_cb = None       # muestra en la app cuánto lleva esperando
        self.last_edit = None      # resumen de la última edición hecha por Claude

    def _parse_response(self, content: str, segments):
        content = content.strip()
        content = re.sub(r'^```(?:json)?\s*', '', content)
        content = re.sub(r'\s*```$', '', content)
        array_match = re.search(r'\[\s*\{.*\}\s*\]', content, re.DOTALL)
        if array_match:
            content = array_match.group(0)
        try:
            classifications = json.loads(content)
        except json.JSONDecodeError:
            print(f"[LLM] Respuesta no es JSON válido ({len(content)} chars): {content[:200]}")
            for s in segments:
                s.setdefault("classification", "CONTEXTUAL")
                s.setdefault("llm_confidence", 0.5)
                s.setdefault("llm_reasoning", "LLM returned non-JSON response")
            return segments
        for c in classifications:
            idx = c["index"]
            if 0 <= idx < len(segments):
                segments[idx]["classification"] = c.get("classification", "CONTEXTUAL")
                conf = c.get("confidence")
                segments[idx]["llm_confidence"] = conf if isinstance(conf, (int, float)) else 0.5
                segments[idx]["llm_reasoning"] = c.get("reasoning", "")
        for s in segments:
            s.setdefault("classification", "CONTEXTUAL")
            s.setdefault("llm_confidence", 0.5)
            s.setdefault("llm_reasoning", "Default classification")
        return segments

    def _call_ollama(self, messages, parse_as_json_list=False):
        client = ollama.Client(timeout=LLM_TIMEOUT)
        response = client.chat(
            model=self.model_name,
            messages=messages,
            options={"temperature": 0.1},
        )
        return response["message"]["content"].strip()

    def _call_cloud(self, messages):
        if not CLOUD_API_KEY:
            raise RuntimeError(
                "Modelo cloud requiere CLOUD_API_KEY configurada.\n"
                "Exporta la variable de entorno, ej:\n"
                "  export CLOUD_API_KEY='tu-api-key'"
            )
        if not HAS_HTTPX:
            raise RuntimeError(
                "Se necesita httpx para modelos cloud. Instala con:\n"
                "  pip install httpx"
            )
        body = {
            "model": self.model_name,
            "messages": messages,
            "temperature": 0.1,
        }
        with httpx.Client(timeout=LLM_TIMEOUT) as client:
            resp = client.post(
                f"{CLOUD_API_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {CLOUD_API_KEY}",
                    "Content-Type": "application/json",
                },
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
        return data["choices"][0]["message"]["content"].strip()

    def _call_lm_studio(self, messages):
        if not HAS_HTTPX:
            raise RuntimeError(
                "Se necesita httpx para LM Studio. Instala con:\n"
                "  pip install httpx"
            )
        body = {
            "model": self.model_name,
            "messages": messages,
            "temperature": 0.1,
        }
        with httpx.Client(timeout=LLM_TIMEOUT) as client:
            resp = client.post(
                f"{LM_STUDIO_BASE_URL}/v1/chat/completions",
                headers={"Content-Type": "application/json"},
                json=body,
            )
            if resp.status_code == 400:
                err_body = resp.json()
                raw_error = err_body.get("error", "")
                if isinstance(raw_error, dict):
                    err_msg = raw_error.get("message", str(raw_error))
                else:
                    err_msg = str(raw_error)
                if "load" in err_msg.lower() and "resource" in err_msg.lower():
                    raise RuntimeError(
                        f"LM Studio no pudo cargar el modelo '{self.model_name}':\n"
                        f"{err_msg}\n\n"
                        f"Prueba con otro modelo más pequeño o cierra otras aplicaciones."
                    )
                raise RuntimeError(
                    f"LM Studio devolvió error 400 para '{self.model_name}':\n{err_msg}"
                )
            resp.raise_for_status()
            data = resp.json()
        return data["choices"][0]["message"]["content"].strip()

    def _get_bedrock_session(self) -> dict:
        # Las credenciales están en el Llavero de macOS (providers.load_aws).
        try:
            import providers
            return providers.load_aws()
        except Exception:
            return {}

    def _call_bedrock(self, messages):
        if not HAS_BOTO3:
            raise RuntimeError(
                "Se necesita boto3 para Bedrock. Instala con:\n"
                "  pip install boto3"
            )
        session_data = self._get_bedrock_session()
        region = session_data.get("region", BEDROCK_REGION)

        errors = []

        if session_data.get("access_key") and session_data.get("secret_key"):
            try:
                return self._call_bedrock_iam(messages, session_data, region)
            except Exception as e:
                errors.append(f"IAM: {type(e).__name__}: {e}")
                print(f"[Bedrock] IAM falló: {e}")

        if session_data.get("api_key"):
            try:
                return self._call_bedrock_mantle(messages, session_data["api_key"], region)
            except Exception as e:
                errors.append(f"API Key: {type(e).__name__}: {e}")
                print(f"[Bedrock] API Key falló: {e}")

        if errors:
            raise RuntimeError(
                "No se pudo conectar con Bedrock.\n" +
                "\n".join(f"  • {err}" for err in errors)
            )
        raise RuntimeError("No hay credenciales de Bedrock configuradas.")

    def _call_bedrock_iam(self, messages, session_data: dict, region: str) -> str:
        system_text = ""
        chat_messages = []
        for msg in messages:
            if msg["role"] == "system":
                system_text = msg["content"]
            else:
                chat_messages.append(msg)

        kwargs = {"region_name": region}
        if session_data.get("access_key"):
            kwargs["aws_access_key_id"] = session_data["access_key"]
        if session_data.get("secret_key"):
            kwargs["aws_secret_access_key"] = session_data["secret_key"]

        from botocore.config import Config
        kwargs["config"] = Config(read_timeout=300, connect_timeout=10)

        client = boto3.client("bedrock-runtime", **kwargs)
        model_id = self.model_name

        cached_key = f"{model_id}:{region}"
        if not hasattr(self, '_working_model_ids'):
            self._working_model_ids = {}
        if cached_key in self._working_model_ids:
            working_id = self._working_model_ids[cached_key]
            print(f"[Bedrock] Usando model ID cacheado: {working_id}")
            try:
                result = self._try_converse(client, working_id, system_text, chat_messages)
                print(f"[Bedrock] converse({working_id}) OK")
                return result
            except Exception as e:
                print(f"[Bedrock] Cacheado falló, reintentando: {e}")
                del self._working_model_ids[cached_key]

        region_prefix = "us"
        if region.startswith("eu"):
            region_prefix = "eu"
        elif region.startswith("ap"):
            region_prefix = "ap"
        elif region.startswith("sa"):
            region_prefix = "sa"
        elif region.startswith("ca"):
            region_prefix = "ca"

        model_ids_to_try = []
        if not model_id.startswith("us.") and not model_id.startswith("eu.") and not model_id.startswith("global.") and not model_id.startswith("ap.") and not model_id.startswith("sa.") and not model_id.startswith("ca."):
            model_ids_to_try.append(f"{region_prefix}.{model_id}")
        model_ids_to_try.append(model_id)

        print(f"[Bedrock] Modelos a intentar: {model_ids_to_try}")

        for mid in model_ids_to_try:
            try:
                result = self._try_converse(client, mid, system_text, chat_messages)
                print(f"[Bedrock] converse({mid}) OK")
                self._working_model_ids[cached_key] = mid
                return result
            except Exception as e:
                print(f"[Bedrock] converse({mid}) falló: {e}")

        for mid in model_ids_to_try:
            try:
                result = self._try_invoke_model(client, mid, system_text, chat_messages)
                print(f"[Bedrock] invoke_model({mid}) OK")
                self._working_model_ids[cached_key] = mid
                return result
            except Exception as e:
                print(f"[Bedrock] invoke_model({mid}) falló: {e}")

        raise RuntimeError(
            f"El modelo '{model_id}' no pudo ser invocado.\n"
            f"Verifica en la consola de Bedrock que el modelo esté habilitado en la región '{region}'."
        )

    def _try_converse(self, client, model_id: str, system_text: str, chat_messages: list) -> str:
        bedrock_messages = [{"role": m["role"], "content": [{"text": m["content"]}]} for m in chat_messages]
        max_tokens = getattr(self, '_current_max_tokens', 4096)
        body = {
            "messages": bedrock_messages,
            "inferenceConfig": {"temperature": 0.1, "maxTokens": max_tokens},
        }
        if system_text:
            body["system"] = [{"text": system_text}]
        response = client.converse(modelId=model_id, **body)
        return response["output"]["message"]["content"][0]["text"].strip()

    def _try_invoke_model(self, client, model_id: str, system_text: str, chat_messages: list) -> str:
        provider = model_id.split(".")[0].lower().replace("us.", "").replace("eu.", "").replace("global.", "")
        max_tokens = getattr(self, '_current_max_tokens', 4096)

        if provider == "anthropic":
            body_dict = {
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": max_tokens,
                "messages": [{"role": m["role"], "content": m["content"]} for m in chat_messages],
            }
            if system_text:
                body_dict["system"] = system_text
            body_str = json.dumps(body_dict)
            response = client.invoke_model(modelId=model_id, contentType="application/json",
                                          accept="application/json", body=body_str)
            result = json.loads(response["body"].read())
            return result["content"][0]["text"].strip()

        if provider == "meta":
            prompt = self._build_llama_prompt(system_text, chat_messages)
            body_dict = {"prompt": prompt, "max_gen_len": max_tokens, "temperature": 0.1, "top_p": 0.9}
            body_str = json.dumps(body_dict)
            response = client.invoke_model(modelId=model_id, contentType="application/json",
                                          accept="application/json", body=body_str)
            result = json.loads(response["body"].read())
            return result["generation"].strip()

        if provider == "mistral":
            prompt = self._build_mistral_prompt(system_text, chat_messages)
            body_dict = {"prompt": prompt, "max_tokens": max_tokens, "temperature": 0.1, "top_p": 0.9}
            body_str = json.dumps(body_dict)
            response = client.invoke_model(modelId=model_id, contentType="application/json",
                                          accept="application/json", body=body_str)
            result = json.loads(response["body"].read())
            return result["outputs"][0]["text"].strip()

        if provider == "amazon":
            if "nova" in model_id.lower():
                nova_messages = [{"role": m["role"], "content": [{"text": m["content"]}]} for m in chat_messages]
                body_dict = {"messages": nova_messages}
                if system_text:
                    body_dict["system"] = [{"text": system_text}]
                body_dict["inferenceConfig"] = {"maxTokens": max_tokens, "temperature": 0.1}
                body_str = json.dumps(body_dict)
                response = client.invoke_model(modelId=model_id, contentType="application/json",
                                              accept="application/json", body=body_str)
                result = json.loads(response["body"].read())
                output = result.get("output", {})
                message = output.get("message", {})
                content_list = message.get("content", [])
                return content_list[0].get("text", "").strip() if content_list else ""
            else:
                full_text = ""
                if system_text:
                    full_text += f"System: {system_text}\n\n"
                for m in chat_messages:
                    full_text += f"{m['role'].capitalize()}: {m['content']}\n"
                body_dict = {
                    "inputText": full_text,
                    "textGenerationConfig": {"maxTokenCount": max_tokens, "temperature": 0.1, "topP": 0.9},
                }
                body_str = json.dumps(body_dict)
                response = client.invoke_model(modelId=model_id, contentType="application/json",
                                              accept="application/json", body=body_str)
                result = json.loads(response["body"].read())
                return result["results"][0]["outputText"].strip()

        if provider == "cohere":
            prompt = self._build_cohere_prompt(system_text, chat_messages)
            body_dict = {"message": prompt, "max_tokens": max_tokens, "temperature": 0.1}
            body_str = json.dumps(body_dict)
            response = client.invoke_model(modelId=model_id, contentType="application/json",
                                          accept="application/json", body=body_str)
            result = json.loads(response["body"].read())
            return result["text"].strip()

        if provider == "ai21":
            prompt = self._build_ai21_prompt(system_text, chat_messages)
            body_dict = {"prompt": prompt, "maxTokens": max_tokens, "temperature": 0.1}
            body_str = json.dumps(body_dict)
            response = client.invoke_model(modelId=model_id, contentType="application/json",
                                          accept="application/json", body=body_str)
            result = json.loads(response["body"].read())
            return result["completions"][0]["data"]["text"].strip()

        body_dict = {"messages": [{"role": m["role"], "content": m["content"]} for m in chat_messages]}
        if system_text:
            body_dict["system"] = [{"text": system_text}]
        body_str = json.dumps(body_dict)
        response = client.invoke_model(modelId=model_id, contentType="application/json",
                                      accept="application/json", body=body_str)
        result = json.loads(response["body"].read())
        if "content" in result:
            return result["content"][0]["text"].strip()
        if "generation" in result:
            return result["generation"].strip()
        if "outputs" in result:
            return result["outputs"][0]["text"].strip()
        return str(result)

    def _build_llama_prompt(self, system_text: str, messages: list) -> str:
        parts = ["<s>"]
        if system_text:
            parts.append(f"[INST] <<SYS>>\n{system_text}\n<</SYS>>\n\n")
        for i, m in enumerate(messages):
            if m["role"] == "user":
                parts.append(f"{m['content']} [/INST]")
            elif m["role"] == "assistant":
                parts.append(f" {m['content']} </s><s>[INST] ")
        return "".join(parts)

    def _build_mistral_prompt(self, system_text: str, messages: list) -> str:
        parts = ["<s>"]
        if system_text:
            parts.append(f"[INST] {system_text}\n\n")
        for m in messages:
            if m["role"] == "user":
                parts.append(f"{m['content']} [/INST]")
            elif m["role"] == "assistant":
                parts.append(f" {m['content']} </s><s>[INST] ")
        return "".join(parts)

    def _build_cohere_prompt(self, system_text: str, messages: list) -> str:
        parts = []
        if system_text:
            parts.append(system_text)
        for m in messages:
            parts.append(f"{m['role'].capitalize()}: {m['content']}")
        return "\n".join(parts)

    def _build_ai21_prompt(self, system_text: str, messages: list) -> str:
        parts = []
        if system_text:
            parts.append(system_text)
        for m in messages:
            parts.append(f"{m['role'].capitalize()}: {m['content']}")
        return "\n".join(parts)

    def _call_bedrock_mantle(self, messages, api_key: str, region: str) -> str:
        """Call Bedrock via the OpenAI-compatible bedrock-mantle endpoint using API key."""
        import httpx as _httpx
        urls_to_try = [
            f"https://bedrock.{region}.amazonaws.com",
            f"https://bedrock-runtime.{region}.amazonaws.com",
        ]
        body = {
            "model": self.model_name,
            "messages": messages,
            "temperature": 0.1,
        }
        last_err = None
        for base_url in urls_to_try:
            try:
                with _httpx.Client(timeout=LLM_TIMEOUT) as client:
                    resp = client.post(
                        f"{base_url}/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                        },
                        json=body,
                    )
                    resp.raise_for_status()
                    data = resp.json()
                if "choices" in data:
                    return data["choices"][0]["message"]["content"].strip()
                if "content" in data:
                    content = data["content"]
                    if isinstance(content, list) and len(content) > 0:
                        return content[0].get("text", str(content[0])).strip()
                    return str(content).strip()
                if "message" in data:
                    msg = data["message"]
                    if isinstance(msg, dict) and "content" in msg:
                        c = msg["content"]
                        if isinstance(c, list) and len(c) > 0:
                            return c[0].get("text", str(c[0])).strip()
                        return str(c).strip()
                return str(data)
            except Exception as e:
                last_err = e
                continue
        raise RuntimeError(f"API Key no funcionó con ningún endpoint: {last_err}")

    # ── Claude Code CLI ───────────────────────────────────────────────────────

    def _call_claude_cli(self, messages) -> str:
        exe = find_claude_cli()
        if not exe:
            raise RuntimeError(
                "No se encontró Claude Code en esta Mac.\n\n"
                "Instálalo en la Terminal con:\n"
                "  curl -fsSL https://claude.ai/install.sh | bash\n"
                "y luego ejecuta `claude` una vez para iniciar sesión con tu cuenta de Claude."
            )
        prompt = "\n\n".join(m["content"] for m in messages)
        model = self.model_name.split(":", 1)[1] if self.model_name.startswith("claude-cli:") else self.model_name

        # Sin ANTHROPIC_API_KEY para que use la sesión de tu cuenta (no la API de pago).
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        # Carpeta vacía: así Claude Code no carga CLAUDE.md ni archivos del proyecto.
        workdir = tempfile.mkdtemp(prefix="audio_resum_claude_")
        cmd = [
            exe, "-p",
            "Sigue las instrucciones del mensaje recibido y responde solo con el JSON pedido.",
            "--output-format", "json",
            "--model", model,
            "--max-turns", "1",
        ]
        stdin_f = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
        out_f = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
        err_f = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
        stdin_f.write(prompt); stdin_f.seek(0)
        try:
            proc = subprocess.Popen(cmd, stdin=stdin_f, stdout=out_f, stderr=err_f,
                                    text=True, cwd=workdir, env=env)
            t0 = time.time()
            last_tick = -1
            while proc.poll() is None:
                if self.cancel_check and self.cancel_check():
                    proc.kill(); proc.wait()
                    raise ClaudeCancelled()
                waited = time.time() - t0
                if waited > CLAUDE_TIMEOUT:
                    proc.kill(); proc.wait()
                    raise ClaudeTimeout(f"Claude no respondió en {CLAUDE_TIMEOUT // 60} minutos.")
                if self._wait_cb and int(waited) // 2 != last_tick:
                    last_tick = int(waited) // 2
                    self._wait_cb(int(waited))
                time.sleep(0.5)
            out_f.seek(0); err_f.seek(0)
            stdout, stderr = out_f.read(), err_f.read()
        finally:
            for f in (stdin_f, out_f, err_f):
                f.close()
            shutil.rmtree(workdir, ignore_errors=True)

        class _P:  # mantiene la interfaz de abajo
            pass
        proc_result = _P(); proc_result.stdout = stdout; proc_result.stderr = stderr
        proc_result.returncode = proc.returncode
        proc = proc_result

        out = (proc.stdout or "").strip()
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            err = (proc.stderr or out or "sin salida").strip()
            if "login" in err.lower() or "auth" in err.lower():
                err += "\n\nAbre la Terminal, ejecuta `claude` e inicia sesión con tu cuenta."
            raise RuntimeError(f"Claude Code falló (código {proc.returncode}):\n{err[:600]}")
        if data.get("is_error"):
            raise RuntimeError(f"Claude Code devolvió un error: {str(data.get('result', data))[:600]}")
        return str(data.get("result", "")).strip()

    @property
    def _editor_name(self):
        return {"anthropic_api": "Claude", "openai_api": "OpenAI",
                "gemini_api": "Gemini"}.get(self.model_type, "Claude")

    def _call_editor(self, text: str) -> str:
        """Una llamada con la transcripción completa: Claude Code (tu cuenta)
        o un proveedor por API key."""
        if self.model_type == "claude_cli":
            return self._call_claude_cli([{"role": "user", "content": text}])
        import providers
        from services.llm.api_providers import CALLERS, APICancelled
        prov = providers.MODEL_TYPE_TO_PROVIDER[self.model_type]
        key = providers.get_key(prov)
        if not key:
            raise RuntimeError(f"No hay API key de {providers.PROVIDERS[prov]['name']}. "
                               "Agrégala en ⚙ Proveedores y API keys.")
        try:
            return CALLERS[self.model_type](
                key, self.model_name, text,
                max_tokens=providers.model_max_tokens(prov, self.model_name),
                cancel_check=self.cancel_check, wait_cb=self._wait_cb)
        except APICancelled:
            raise ClaudeCancelled()

    def _log_claude(self, name: str, content: str):
        try:
            os.makedirs(CLAUDE_LOG_DIR, exist_ok=True)
            with open(os.path.join(CLAUDE_LOG_DIR, name), "w", encoding="utf-8") as f:
                f.write(content)
        except Exception as e:
            print(f"[Claude] No se pudo guardar log {name}: {e}")

    def _classify_with_claude(
        self, segments, duration, target_minutes, deep_analysis=False, progress_callback=None,
    ) -> List[Dict]:
        """Claude lee la transcripción completa en una sola llamada, la agrupa en
        bloques de sentido completos y, si hay duración objetivo, decide qué bloques
        cortar para llegar a ella. Después la app verifica la duración real."""
        total = len(segments)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target_s = (target_minutes or 0) * 60
        has_target = 0 < target_s < duration

        def prog(pct, msg):
            if progress_callback:
                progress_callback(pct, msg)

        lines = "\n".join(
            f"[{k}] {_fmt_clock(s['start_time'])} {s['text'].strip()}" for k, s in enumerate(segments)
        )
        if has_target:
            goal = (
                f"- Duración objetivo: {_fmt_clock(target_s)} ({target_minutes:g} minutos)\n"
                f"- Debes recortar aproximadamente {_fmt_clock(duration - target_s)} "
                f"(tolerancia ±{_fmt_clock(self._tolerance(target_s))})."
            )
        else:
            goal = "- No hay duración objetivo: clasifica los bloques y deja \"cortar\": false en todos."
        prompt = CLAUDE_EDIT_PROMPT.format(
            actual_duration=_fmt_clock(duration), num_segments=total,
            last_index=total - 1, goal=goal,
        ) + f"\n\nTRANSCRIPCIÓN ({total} segmentos, formato: [índice] minuto:segundo de inicio, texto):\n{lines}"

        state = {"msg": f"{self._editor_name}: leyendo la transcripción completa y armando la edición"}
        self._wait_cb = lambda sec: prog(60, f"{state['msg']} · {sec // 60}:{sec % 60:02d}")

        def ask(text, label):
            self._log_claude(f"{stamp}_{label}_prompt.txt", text)
            try:
                content = self._call_editor(text)
            except ClaudeTimeout:
                prog(60, "Claude tardó demasiado; reintentando...")
                try:
                    content = self._call_editor(text)
                except ClaudeTimeout:
                    raise RuntimeError(
                        f"Claude no respondió en dos intentos de {CLAUDE_TIMEOUT // 60} minutos.\n\n"
                        "Puede que se haya alcanzado el límite de uso de tu plan de Claude o que haya "
                        "un problema de conexión. Para revisarlo, abre la Terminal y ejecuta `claude`.")
            self._log_claude(f"{stamp}_{label}_respuesta.json", content)
            return content

        # 1) Propuesta de edición completa
        prog(60, state["msg"])
        plan, problem = self._parse_edit_plan(ask(prompt, "edicion"), total)
        if problem:
            state["msg"] = f"{self._editor_name}: corrigiendo la respuesta"
            plan, problem = self._parse_edit_plan(ask(
                prompt + f"\n\nTu respuesta anterior no se pudo usar: {problem}\n"
                "Devuelve de nuevo el JSON completo cumpliendo todas las reglas.", "edicion_correccion"), total)
            if problem:
                raise RuntimeError(f"Claude devolvió una edición que no se pudo usar: {problem}")

        # 2) Verificar la duración real y, si se desvía, pedir un ajuste a Claude (una vez)
        notes = []
        if has_target:
            result_s = duration - self._cut_seconds(plan, segments, duration)
            if abs(result_s - target_s) > self._tolerance(target_s):
                diff = result_s - target_s
                state["msg"] = f"{self._editor_name}: ajustando la edición a la duración pedida"
                prog(80, state["msg"])
                fix = (
                    prompt + "\n\nPROPUESTA ANTERIOR:\n" + json.dumps(plan, ensure_ascii=False) +
                    f"\n\nCon esa propuesta el audio queda en {_fmt_clock(result_s)}, pero el objetivo es "
                    f"{_fmt_clock(target_s)}: {'sobran' if diff > 0 else 'faltan'} {_fmt_clock(abs(diff))}. "
                    + ("Corta más contenido (bloques completos, empezando por lo menos importante)."
                       if diff > 0 else "Recupera contenido (devuelve bloques al audio, empezando por lo más valioso).")
                    + " Puedes dividir un bloque si necesitas precisión. Devuelve el JSON completo corregido."
                )
                plan2, problem2 = self._parse_edit_plan(ask(fix, "ajuste_duracion"), total)
                if not problem2:
                    # Si el ajuste no repite las sugerencias, se conservan las primeras.
                    for k in ("inicio_sugerido", "momentos_impacto", "prescindibles"):
                        if k not in plan2 and k in plan:
                            plan2[k] = plan[k]
                    plan = plan2
                    result_s = duration - self._cut_seconds(plan, segments, duration)
            if abs(result_s - target_s) > self._tolerance(target_s):
                self._local_adjust(plan, segments, duration, target_s)
                notes.append("ajuste automático de la app")

        # 3) Volcar los bloques a los segmentos
        for b_no, b in enumerate(plan["bloques"], 1):
            for k in range(b["desde"], b["hasta"] + 1):
                segments[k]["classification"] = b["clase"]
                segments[k]["llm_confidence"] = b["confianza"]
                segments[k]["llm_reasoning"] = f"Bloque {b_no}: {b['razon']}"
                segments[k]["ai_cut"] = bool(has_target and b["cortar"])
        self.last_edit = {
            "tema": plan.get("tema_central", ""),
            "bloques": len(plan["bloques"]),
            "notas": notes,
            "sugerencias": {k: plan[k] for k in
                            ("inicio_sugerido", "momentos_impacto", "prescindibles") if k in plan},
        }
        self._log_claude(f"{stamp}_edicion_final.json", json.dumps(plan, ensure_ascii=False, indent=1))
        return segments

    @staticmethod
    def _tolerance(target_s: float) -> float:
        return max(30.0, target_s * 0.02)

    @staticmethod
    def _block_span(b, segments, duration) -> float:
        nxt = segments[b["hasta"] + 1]["start_time"] if b["hasta"] + 1 < len(segments) else duration
        return max(0.0, nxt - segments[b["desde"]]["start_time"])

    def _cut_seconds(self, plan, segments, duration) -> float:
        return sum(self._block_span(b, segments, duration) for b in plan["bloques"] if b["cortar"])

    def _local_adjust(self, plan, segments, duration, target_s):
        """Último recurso si Claude no llegó a la duración: añade o devuelve
        bloques completos (nunca fragmentos) hasta quedar lo más cerca posible."""
        rank = {"REDUNDANT": 0, "CONTEXTUAL": 1, "RELEVANT": 2}
        tol = self._tolerance(target_s)
        for _ in range(len(plan["bloques"])):
            diff = (duration - self._cut_seconds(plan, segments, duration)) - target_s
            if abs(diff) <= tol:
                return
            if diff > 0:   # falta cortar
                pool = [b for b in plan["bloques"] if not b["cortar"] and b["clase"] != "RELEVANT"]
                pool.sort(key=lambda b: (rank[b["clase"]], -b["confianza"]))
            else:          # se cortó de más
                pool = [b for b in plan["bloques"] if b["cortar"]]
                pool.sort(key=lambda b: (-rank[b["clase"]], b["confianza"]))
            if not pool:
                return
            need = abs(diff)
            fit = [b for b in pool if self._block_span(b, segments, duration) <= need + tol]
            b = fit[0] if fit else min(pool, key=lambda b: self._block_span(b, segments, duration))
            if not fit and self._block_span(b, segments, duration) - need > need:
                return  # cualquier bloque nos alejaría más del objetivo
            b["cortar"] = not b["cortar"]
            b["razon"] += " (ajuste de duración)"

    @staticmethod
    def _parse_edit_plan(content: str, total: int):
        """Devuelve (plan, problema). Valida que los bloques cubran todos los segmentos."""
        text = re.sub(r'^```(?:json)?\s*|\s*```$', '', content.strip())
        m = re.search(r'\{.*\}', text, re.DOTALL)
        try:
            data = json.loads(m.group(0) if m else text)
        except (json.JSONDecodeError, AttributeError):
            return None, "no es un JSON válido."
        raw = data.get("bloques") if isinstance(data, dict) else None
        if not isinstance(raw, list) or not raw:
            return None, "falta la lista \"bloques\"."
        blocks = []
        for b in raw:
            try:
                d, h = int(b["desde"]), int(b["hasta"])
            except (KeyError, TypeError, ValueError):
                continue
            cls = str(b.get("clase", "")).upper()
            if cls not in ("RELEVANT", "CONTEXTUAL", "REDUNDANT"):
                cls = "CONTEXTUAL"
            conf = b.get("confianza")
            blocks.append({
                "desde": max(0, d), "hasta": min(total - 1, h), "clase": cls,
                "confianza": float(conf) if isinstance(conf, (int, float)) else 0.7,
                "razon": str(b.get("razon", "")).strip(),
                "cortar": bool(b.get("cortar", False)),
            })
        blocks = sorted((b for b in blocks if b["desde"] <= b["hasta"]), key=lambda b: b["desde"])
        # Normalizar: sin huecos ni solapes
        fixed, nxt, gaps = [], 0, 0
        for b in blocks:
            if b["hasta"] < nxt:
                continue                       # totalmente solapado
            if b["desde"] > nxt:               # hueco: se conserva sin clasificar
                gaps += b["desde"] - nxt
                fixed.append({"desde": nxt, "hasta": b["desde"] - 1, "clase": "CONTEXTUAL",
                              "confianza": 0.5, "razon": "Claude no incluyó estos segmentos",
                              "cortar": False})
            b["desde"] = max(b["desde"], nxt)
            fixed.append(b)
            nxt = b["hasta"] + 1
        if nxt < total:
            gaps += total - nxt
            fixed.append({"desde": nxt, "hasta": total - 1, "clase": "CONTEXTUAL", "confianza": 0.5,
                          "razon": "Claude no incluyó estos segmentos", "cortar": False})
        if gaps > max(3, total * 0.05):
            return None, (f"dejó {gaps} de {total} segmentos fuera de los bloques; "
                          f"los bloques deben cubrir del 0 al {total - 1} sin huecos.")
        out = {"bloques": fixed}
        if isinstance(data, dict) and data.get("tema_central"):
            out["tema_central"] = str(data["tema_central"])
        # Sugerencias de edición: opcionales; si faltan o vienen mal se
        # calculan después en la app (suggestions.heuristic).
        if isinstance(data, dict):
            if isinstance(data.get("inicio_sugerido"), dict):
                out["inicio_sugerido"] = data["inicio_sugerido"]
            for k in ("momentos_impacto", "prescindibles"):
                if isinstance(data.get(k), list):
                    out[k] = [x for x in data[k] if isinstance(x, dict)]
        return out, None

    def _llm_chat(self, messages, max_tokens_override=None):
        total_chars = sum(len(m["content"]) for m in messages)
        self._current_max_tokens = max_tokens_override or (16384 if total_chars > 5000 else 4096)
        if self.model_type == "claude_cli":
            return self._call_claude_cli(messages)
        if self.model_type in API_MODEL_TYPES:
            return self._call_editor("\n\n".join(m["content"] for m in messages))
        if self.model_type == "bedrock":
            return self._call_bedrock(messages)
        if self.model_type == "cloud":
            return self._call_cloud(messages)
        if self.model_type == "lm_studio":
            return self._call_lm_studio(messages)
        if not HAS_OLLAMA:
            raise RuntimeError("ollama package not installed")
        return self._call_ollama(messages)

    def _ensure_model_available(self) -> bool:
        if self.model_type in ("cloud", "lm_studio", "bedrock", "claude_cli") + API_MODEL_TYPES:
            return True
        try:
            local = ollama.list()
            local_names = {m.model for m in local.models}
            if self.model_name in local_names:
                return True
            print(f"Modelo '{self.model_name}' no está local. Intentando descargar...")
            pull_client = ollama.Client(timeout=120)
            pull_client.pull(self.model_name)
            print(f"  descarga completada.")
            return True
        except Exception as e:
            print(f"No se pudo obtener el modelo '{self.model_name}': {e}")
            return False

    BATCH_SIZE = 15

    def _classify_all_at_once(
        self, segments, full_context, duration, target_minutes, topic_analysis=None, progress_callback=None,
    ) -> List[Dict]:
        total = len(segments)
        ctx_preview = full_context[:2000] if full_context else ""
        topic_info = topic_analysis[:2000] if topic_analysis else None
        cloud_batch_size = 50

        for batch_start in range(0, total, cloud_batch_size):
            batch_end = min(batch_start + cloud_batch_size, total)
            batch = segments[batch_start:batch_end]
            batch_json = json.dumps([
                {"index": k, "text": s["text"],
                 "start_time": round(s["start_time"], 2),
                 "end_time": round(s["end_time"], 2)}
                for k, s in enumerate(batch, start=batch_start)
            ])

            system = (
                f"Eres un editor de contenido experto. Clasifica cada segmento como RELEVANT, "
                f"CONTEXTUAL o REDUNDANT.\n\n"
                f"TEMA GENERAL: {ctx_preview}\n"
                + (f"ANÁLISIS: {topic_info}\n" if topic_info else "")
                + "\nSé crítico: solo RELEVANT si es indispensable. "
                "Responde SOLO con un array JSON. "
                'Cada objeto: "index" (int), "classification" (RELEVANT|CONTEXTUAL|REDUNDANT), '
                '"confidence" (0-1), "reasoning" (string, máx 12 palabras).'
            )
            user = (
                f"Clasifica estos segmentos ({batch_start}-{batch_end-1} de {total}):\n\n"
                f"{batch_json}"
            )

            try:
                if progress_callback:
                    pct = 58 + int((batch_end / total) * 37)
                    progress_callback(pct, f"Analizando segmentos {batch_start}-{batch_end-1} de {total}...")
                print(f"  Enviando batch {batch_start}-{batch_end-1} ({len(user)} chars)...")
                content = self._llm_chat([
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ])
                self._parse_response(content, segments)
                print(f"  Batch {batch_start}-{batch_end-1} OK")
            except Exception as e:
                print(f"  Batch {batch_start}-{batch_end-1} error: {e}")
                if progress_callback:
                    progress_callback(58, f"⚠️ Error: {str(e)[:120]}")
                self._fallback_classify(batch)

        return segments

    def _classify_all_at_once_deep(
        self, segments, full_context, duration, target_minutes, progress_callback=None,
    ) -> List[Dict]:
        print("Fase 1/2: Analizando contexto y estructura narrativa...")
        topic_analysis = None
        try:
            topic_analysis = self._analyze_context(full_context, duration, target_minutes, len(segments))
            topic_analysis = re.sub(r'^```(?:json)?\s*', '', topic_analysis)
            topic_analysis = re.sub(r'\s*```$', '', topic_analysis)
            print(f"  Análisis obtenido ({len(topic_analysis)} chars).")
        except Exception as e:
            print(f"  Análisis de contexto no disponible: {e}")

        print("Fase 2/2: Clasificando segmentos...")
        return self._classify_all_at_once(segments, full_context, duration, target_minutes, topic_analysis, progress_callback)

    def _analyze_context(self, full_context: str, duration: float, target_minutes: float, num_segments: int) -> str:
        truncated = full_context[:8000]
        system = CONTEXT_ANALYSIS_PROMPT.format(
            actual_duration=_fmt_dur(duration),
            target_minutes=f"{target_minutes:.0f}" if target_minutes else "N/A",
            num_segments=num_segments,
        )
        user_prompt = f"TRANSCRIPCIÓN (primeros {len(truncated)} caracteres):\n\n{truncated}"
        content = self._llm_chat([
            {"role": "system", "content": system},
            {"role": "user", "content": user_prompt},
        ])
        return content

    def classify_segments(
        self,
        segments: List[Dict],
        full_context: str,
        duration: float = 0.0,
        target_minutes: float = 0.0,
        deep_analysis: bool = False,
        progress_callback=None,
    ) -> List[Dict]:
        if not segments:
            return segments

        if self.model_type in ("claude_cli",) + API_MODEL_TYPES:
            return self._classify_with_claude(
                segments, duration, target_minutes,
                deep_analysis=deep_analysis, progress_callback=progress_callback,
            )

        topic_analysis = None  # antes quedaba sin definir en modo local normal (UnboundLocalError)

        if self.model_type == "local":
            if not HAS_OLLAMA:
                print("ollama package not installed, using fallback classification")
                return self._fallback_classify(segments)
            if not self._ensure_model_available():
                return self._fallback_classify(segments)

        use_all_at_once = self.model_type in ("bedrock", "cloud", "lm_studio")

        if deep_analysis:
            if use_all_at_once:
                return self._classify_all_at_once_deep(segments, full_context, duration, target_minutes, progress_callback)
            elif len(segments) <= 60:
                return self._classify_two_phase(segments, full_context, duration, target_minutes, progress_callback)
            else:
                print("Fase 1/2: Analizando contexto y estructura narrativa...")
                topic_analysis = None
                try:
                    topic_analysis = self._analyze_context(full_context, duration, target_minutes, len(segments))
                    topic_analysis = re.sub(r'^```(?:json)?\s*', '', topic_analysis)
                    topic_analysis = re.sub(r'\s*```$', '', topic_analysis)
                    print(f"  Análisis obtenido ({len(topic_analysis)} chars).")
                except Exception as e:
                    print(f"  Análisis de contexto no disponible: {e}")
                return self._classify_batched(segments, full_context, duration, target_minutes, topic_analysis, progress_callback)

        if use_all_at_once:
            return self._classify_all_at_once(segments, full_context, duration, target_minutes, progress_callback=progress_callback)

        if deep_analysis and len(segments) <= 60:
            return self._classify_two_phase(segments, full_context, duration, target_minutes, progress_callback)

        if deep_analysis:
            print("Fase 1/2: Analizando contexto y estructura narrativa...")
            topic_analysis = None
            try:
                topic_analysis = self._analyze_context(full_context, duration, target_minutes, len(segments))
                topic_analysis = re.sub(r'^```(?:json)?\s*', '', topic_analysis)
                topic_analysis = re.sub(r'\s*```$', '', topic_analysis)
                print(f"  Análisis obtenido ({len(topic_analysis)} chars).")
            except Exception as e:
                print(f"  Análisis de contexto no disponible: {e}")

        return self._classify_batched(segments, full_context, duration, target_minutes, topic_analysis, progress_callback)

    def _classify_batched(
        self, segments, full_context, duration, target_minutes, topic_analysis=None, progress_callback=None,
    ) -> List[Dict]:
        total = len(segments)
        ctx_preview = full_context[:500] if full_context else ""
        topic_info = topic_analysis[:800] if topic_analysis else None

        for batch_start in range(0, total, self.BATCH_SIZE):
            batch_end = min(batch_start + self.BATCH_SIZE, total)

            surrounding = ""
            before_start = max(0, batch_start - 2)
            if before_start < batch_start:
                surrounding += "Contexto anterior:\n" + "\n".join(
                    f"[{_fmt_dur(segments[k]['start_time'])}] {segments[k]['text']}"
                    for k in range(before_start, batch_start)
                ) + "\n\n"

            batch_json = json.dumps([
                {"index": k, "text": segments[k]["text"],
                 "start_time": round(segments[k]["start_time"], 2),
                 "end_time": round(segments[k]["end_time"], 2)}
                for k in range(batch_start, batch_end)
            ])
            surrounding += f"SEGMENTOS {batch_start}-{batch_end-1} (a clasificar):\n{batch_json}"

            after_end = min(total, batch_end + 2)
            if after_end > batch_end:
                surrounding += "\n\nContexto posterior:\n" + "\n".join(
                    f"[{_fmt_dur(segments[k]['start_time'])}] {segments[k]['text']}"
                    for k in range(batch_end, after_end)
                )

            system = (
                f"Eres un editor de contenido experto. Clasifica cada segmento como RELEVANT, "
                f"CONTEXTUAL o REDUNDANT.\n\n"
                f"TEMA GENERAL: {ctx_preview}\n"
                + (f"ANÁLISIS: {topic_info}\n" if topic_info else "")
                + "\nSé crítico: solo RELEVANT si es indispensable. "
                "Responde SOLO con un array JSON. "
                'Cada objeto: "index" (int), "classification" (RELEVANT|CONTEXTUAL|REDUNDANT), '
                '"confidence" (0-1), "reasoning" (string, máx 12 palabras).'
            )

            user = (
                f"Clasifica estos segmentos ({batch_start}-{batch_end-1} de {total}):\n\n"
                f"{surrounding}"
            )

            batch = segments[batch_start:batch_end]
            try:
                content = self._llm_chat([
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ])
                self._parse_response(content, segments)
                print(f"  Batch {batch_start}-{batch_end-1} OK")
            except Exception as e:
                err_msg = f"Batch {batch_start}-{batch_end-1}: {type(e).__name__}: {e}"
                print(f"  {err_msg}")
                if progress_callback:
                    progress_callback(55, f"⚠️ Error Bedrock: {str(e)[:120]}")
                self._fallback_classify(batch)

        return segments

    def _classify_two_phase(
        self, segments, full_context, duration, target_minutes, progress_callback=None,
    ) -> List[Dict]:
        print("Fase 1/2: Analizando contexto y estructura narrativa...")
        try:
            topic_analysis = self._analyze_context(full_context, duration, target_minutes, len(segments))
        except Exception as e:
            print(f"Error en análisis de contexto: {e}. Usando clasificación simple.")
            return self._classify_batched(segments, full_context, duration, target_minutes, progress_callback=progress_callback)

        print(f"  Análisis obtenido ({len(topic_analysis)} chars).")
        topic_analysis = re.sub(r'^```(?:json)?\s*', '', topic_analysis)
        topic_analysis = re.sub(r'\s*```$', '', topic_analysis)
        print("Fase 2/2: Clasificando segmentos por lotes...")
        return self._classify_batched(segments, full_context, duration, target_minutes, topic_analysis, progress_callback)

    def _fallback_classify(self, segments: List[Dict]) -> List[Dict]:
        single_fillers = {"um", "uh", "ah", "er", "like", "basically", "actually", "literally", "anyway"}
        multi_fillers = {"you know", "i mean", "sort of", "kind of", "so yeah"}

        def has_filler(text: str) -> bool:
            words = text.split()
            for fw in single_fillers:
                if fw in words:
                    return True
            for fw in multi_fillers:
                if re.search(r'\b' + re.escape(fw) + r'\b', text):
                    return True
            return False

        for s in segments:
            text = s.get("text", "").lower().strip()
            words = text.split()
            word_count = len(words)

            if word_count <= 3:
                s["classification"] = "REDUNDANT"
                s["llm_confidence"] = 0.65
                s["llm_reasoning"] = "Very short segment, likely filler"
            elif word_count <= 5 and has_filler(text):
                s["classification"] = "REDUNDANT"
                s["llm_confidence"] = 0.7
                s["llm_reasoning"] = "Contains filler words"
            elif has_filler(text):
                s["classification"] = "CONTEXTUAL"
                s["llm_confidence"] = 0.55
                s["llm_reasoning"] = "Some filler but has content"
            else:
                s["classification"] = "RELEVANT"
                s["llm_confidence"] = 0.6
                s["llm_reasoning"] = "Contains substantive content"

        return segments
