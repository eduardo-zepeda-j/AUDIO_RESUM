"""Llamadas a modelos por API key: Claude (SDK oficial de Anthropic), OpenAI y
Google Gemini (HTTP). Todas devuelven el texto de la respuesta y respetan la
cancelación de la app mientras esperan."""
import json
import threading
import time
import urllib.error
import urllib.request

def _ssl_context():
    """El Python de python.org en macOS no trae certificados para urllib;
    se usan los de certifi (instalado con el SDK de Anthropic)."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()

API_TIMEOUT = 900  # segundos

# Modelos actuales de Claude donde se fija el nivel de esfuerzo explícitamente
# (Opus 5.5 por defecto usa "medium"; la edición completa merece "high").
_EFFORT_MODELS = ("claude-opus-5", "claude-sonnet-5", "claude-haiku-5", "claude-fable-5",
                  "claude-mythos-5", "claude-opus-4-6", "claude-opus-4-7", "claude-opus-4-8",
                  "claude-sonnet-4-6")
# Modelos con respaldo automático del servidor si el modelo rechaza la petición.
_FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5",
                    "claude-opus-5", "claude-sonnet-5-5")


class APICancelled(Exception):
    pass


def call_anthropic(key, model, prompt, max_tokens=None, cancel_check=None, wait_cb=None):
    import anthropic
    client = anthropic.Anthropic(api_key=key, timeout=API_TIMEOUT, max_retries=2)
    kwargs = dict(
        model=model,
        max_tokens=min(64000, max_tokens or 64000),
        messages=[{"role": "user", "content": prompt}],
    )
    if model.startswith(_EFFORT_MODELS):
        kwargs["output_config"] = {"effort": "high"}
    if model in _FALLBACK_MODELS:
        stream_cm = client.beta.messages.stream(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
    else:
        stream_cm = client.messages.stream(**kwargs)

    t0 = time.time(); last = -1
    try:
        with stream_cm as stream:
            for _event in stream:
                if cancel_check and cancel_check():
                    raise APICancelled()
                waited = int(time.time() - t0)
                if wait_cb and waited // 2 != last:
                    last = waited // 2
                    wait_cb(waited)
            msg = stream.get_final_message()
    except APICancelled:
        raise
    except anthropic.AuthenticationError:
        raise RuntimeError("La clave de Anthropic no es válida. Revísala en ⚙ Proveedores y API keys.")
    except anthropic.PermissionDeniedError as e:
        raise RuntimeError(f"La clave de Anthropic no tiene permiso para este modelo: {e.message}")
    except anthropic.NotFoundError:
        raise RuntimeError(f"El modelo {model} no está disponible para esta clave. Pulsa ↻ para actualizar la lista.")
    except anthropic.RateLimitError:
        raise RuntimeError("Anthropic: se alcanzó el límite de uso de la cuenta. Espera un momento y reintenta.")
    except anthropic.BadRequestError as e:
        raise RuntimeError(f"Anthropic rechazó la petición: {e.message}")
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"Anthropic respondió con error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        raise RuntimeError("No se pudo conectar con Anthropic. Revisa tu conexión a internet.")

    if msg.stop_reason == "refusal":
        cat = getattr(getattr(msg, "stop_details", None), "category", None)
        raise RuntimeError("Claude no quiso procesar esta transcripción" + (f" ({cat})." if cat else "."))
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("La respuesta de Claude quedó cortada (límite de tokens). Prueba con un modelo mayor.")
    return "".join(b.text for b in msg.content if b.type == "text").strip()


def _blocking_http(url, headers, body, cancel_check, wait_cb):
    """Hace la petición en un hilo y espera revisando la cancelación."""
    box = {}

    def work():
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=API_TIMEOUT, context=_ssl_context()) as r:
                box["data"] = json.loads(r.read())
        except urllib.error.HTTPError as e:
            box["err"] = (e.code, e.read().decode(errors="ignore")[:500])
        except Exception as e:
            box["err"] = (None, str(e))
    th = threading.Thread(target=work, daemon=True); th.start()
    t0 = time.time(); last = -1
    while th.is_alive():
        if cancel_check and cancel_check():
            raise APICancelled()
        waited = int(time.time() - t0)
        if wait_cb and waited // 2 != last:
            last = waited // 2
            wait_cb(waited)
        th.join(0.5)
    if "err" in box:
        code, text = box["err"]
        if code in (401, 403) or "API_KEY_INVALID" in text or "API key not valid" in text:
            raise RuntimeError("La clave no es válida o no tiene permiso para este modelo.")
        if code == 429:
            raise RuntimeError("Se alcanzó el límite de uso de la cuenta. Espera un momento y reintenta.")
        raise RuntimeError(f"Error {code or ''} del proveedor: {text}".strip())
    return box["data"]


def call_openai(key, model, prompt, max_tokens=None, cancel_check=None, wait_cb=None):
    data = _blocking_http(
        "https://api.openai.com/v1/chat/completions",
        {"Authorization": f"Bearer {key}"},
        {"model": model, "messages": [{"role": "user", "content": prompt}]},
        cancel_check, wait_cb)
    choice = (data.get("choices") or [{}])[0]
    if choice.get("finish_reason") == "length":
        raise RuntimeError("La respuesta de OpenAI quedó cortada (límite de tokens).")
    return (choice.get("message", {}).get("content") or "").strip()


def call_gemini(key, model, prompt, max_tokens=None, cancel_check=None, wait_cb=None):
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    if max_tokens:
        body["generationConfig"]["maxOutputTokens"] = max_tokens
    data = _blocking_http(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        {"x-goog-api-key": key}, body, cancel_check, wait_cb)
    cands = data.get("candidates") or []
    if not cands:
        reason = (data.get("promptFeedback") or {}).get("blockReason")
        raise RuntimeError("Gemini no devolvió respuesta" + (f" ({reason})." if reason else "."))
    if cands[0].get("finishReason") == "MAX_TOKENS":
        raise RuntimeError("La respuesta de Gemini quedó cortada (límite de tokens).")
    parts = cands[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts).strip()


CALLERS = {"anthropic_api": call_anthropic, "openai_api": call_openai, "gemini_api": call_gemini}
