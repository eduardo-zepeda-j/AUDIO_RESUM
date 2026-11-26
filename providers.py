"""Proveedores de IA con API key: Claude (Anthropic), OpenAI y Google Gemini.

- Las claves se guardan en el Llavero de macOS (servicio "AUDIO_RESUM"), no en
  archivos del proyecto. Fuera de macOS se usa un archivo con permisos 600 en la
  carpeta de soporte de la app.
- La lista de modelos de cada proveedor (sin secretos) se guarda en
  ~/Library/Application Support/AUDIO_RESUM/providers.json para no consultarla
  en cada arranque; se actualiza al guardar la clave o con ↻.
"""
import json
import os
import subprocess
import sys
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

KEYCHAIN_SERVICE = "AUDIO_RESUM"

PROVIDERS = {
    "anthropic": {
        "name": "Claude (Anthropic)",
        "model_type": "anthropic_api",
        "badge": ("Claude API", "#E8957A", "#3B1A10"),
        "hint": "Empieza con sk-ant-…  ·  console.anthropic.com → API Keys",
        "default_models": [("claude-opus-5-5", "Claude Opus 5.5"),
                           ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
                           ("claude-haiku-5-5", "Claude Haiku 5.5")],
    },
    "openai": {
        "name": "OpenAI",
        "model_type": "openai_api",
        "badge": ("OpenAI", "#6EE7B7", "#022C22"),
        "hint": "Empieza con sk-…  ·  platform.openai.com → API keys",
        "default_models": [],
    },
    "gemini": {
        "name": "Google Gemini",
        "model_type": "gemini_api",
        "badge": ("Gemini", "#A5B4FC", "#1E1B4B"),
        "hint": "aistudio.google.com → Get API key",
        "default_models": [],
    },
}

MODEL_TYPE_TO_PROVIDER = {v["model_type"]: k for k, v in PROVIDERS.items()}


def _support_dir():
    if sys.platform == "darwin":
        d = os.path.expanduser("~/Library/Application Support/AUDIO_RESUM")
    else:
        d = os.path.join(os.path.expanduser("~"), ".audio_resum")
    os.makedirs(d, exist_ok=True)
    return d


# ── claves ───────────────────────────────────────────────────────────────────

def _fallback_path():
    return os.path.join(_support_dir(), "api_keys.json")


def _read_fallback():
    try:
        with open(_fallback_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_fallback(data):
    p = _fallback_path()
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)


def get_key(provider: str) -> str:
    if sys.platform == "darwin":
        r = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE,
                            "-a", provider, "-w"], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else ""
    return _read_fallback().get(provider, "")


def set_key(provider: str, key: str):
    key = key.strip()
    if sys.platform == "darwin":
        r = subprocess.run(["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE,
                            "-a", provider, "-l",
                            f"AUDIO_RESUM · {PROVIDERS.get(provider, {}).get('name', provider)}",
                            "-w", key], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"No se pudo guardar en el Llavero: {r.stderr.strip()}")
    else:
        d = _read_fallback(); d[provider] = key; _write_fallback(d)


def delete_key(provider: str):
    if sys.platform == "darwin":
        subprocess.run(["security", "delete-generic-password", "-s", KEYCHAIN_SERVICE,
                        "-a", provider], capture_output=True)
    else:
        d = _read_fallback(); d.pop(provider, None); _write_fallback(d)
    cfg = _load_cfg(); cfg.pop(provider, None); _save_cfg(cfg)


def mask(key: str) -> str:
    return (key[:7] + "…" + key[-4:]) if len(key) > 14 else "•" * len(key)


# ── modelos (lista guardada, sin secretos) ───────────────────────────────────

def _cfg_path():
    return os.path.join(_support_dir(), "providers.json")


def _load_cfg():
    try:
        with open(_cfg_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_cfg(cfg):
    with open(_cfg_path(), "w") as f:
        json.dump(cfg, f, indent=1)


def configured_providers():
    """{proveedor: [{"id", "name", "max_tokens"}…]} de los que tienen clave."""
    cfg = _load_cfg()
    out = {}
    for p, info in PROVIDERS.items():
        if not get_key(p):
            continue
        models = cfg.get(p, {}).get("models") or [
            {"id": i, "name": n, "max_tokens": None} for i, n in info["default_models"]]
        if models:
            out[p] = models
    return out


def model_max_tokens(provider: str, model_id: str):
    for m in _load_cfg().get(provider, {}).get("models", []):
        if m["id"] == model_id:
            return m.get("max_tokens")
    return None


def _http_json(url, headers, data=None, timeout=20):
    req = urllib.request.Request(url, headers=headers,
                                 data=json.dumps(data).encode() if data is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="ignore")[:400]
        if e.code in (401, 403) or "API_KEY_INVALID" in body or "API key not valid" in body:
            raise RuntimeError("La clave no es válida o no tiene permiso.")
        raise RuntimeError(f"Error {e.code} del proveedor: {body}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"No se pudo conectar: {e.reason}")


def fetch_models(provider: str, key: str):
    """Consulta los modelos disponibles con esa clave (también valida la clave)."""
    if provider == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=key, timeout=20, max_retries=1)
        try:
            models = []
            for m in client.models.list(limit=100):
                if not m.id.startswith("claude-") or getattr(m, "deprecated_at", None):
                    continue
                models.append({"id": m.id, "name": m.display_name or m.id,
                               "max_tokens": getattr(m, "max_tokens", None)})
        except anthropic.AuthenticationError:
            raise RuntimeError("La clave de Anthropic no es válida.")
        except anthropic.PermissionDeniedError:
            raise RuntimeError("La clave de Anthropic no tiene permiso para usar la API.")
        except anthropic.APIConnectionError:
            raise RuntimeError("No se pudo conectar con Anthropic. Revisa tu conexión.")
        except anthropic.APIStatusError as e:
            raise RuntimeError(f"Anthropic respondió con error {e.status_code}: {e.message}")
        # Opus primero, luego Sonnet, Haiku y el resto (la API ya los da del más nuevo al más viejo)
        rank = lambda m: next((i for i, k in enumerate(("opus", "sonnet", "haiku", "fable")) if k in m["id"]), 9)
        return sorted(models, key=rank)

    if provider == "openai":
        data = _http_json("https://api.openai.com/v1/models", {"Authorization": f"Bearer {key}"})
        skip = ("audio", "realtime", "image", "embedding", "tts", "transcribe", "whisper",
                "dall-e", "moderation", "search", "instruct", "codex", "computer")
        ids = sorted({m["id"] for m in data.get("data", [])
                      if (m["id"].startswith("gpt-") or m["id"][:2] in ("o1", "o3", "o4"))
                      and not any(s in m["id"] for s in skip)}, reverse=True)
        return [{"id": i, "name": i, "max_tokens": None} for i in ids]

    if provider == "gemini":
        data = _http_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                          {"x-goog-api-key": key})
        out = []
        for m in data.get("models", []):
            mid = m.get("name", "").split("/", 1)[-1]
            if "gemini" not in mid or "generateContent" not in m.get("supportedGenerationMethods", []):
                continue
            if any(s in mid for s in ("embedding", "image", "tts", "audio", "live")):
                continue
            out.append({"id": mid, "name": m.get("displayName") or mid,
                        "max_tokens": m.get("outputTokenLimit")})
        return sorted(out, key=lambda m: m["id"], reverse=True)

    raise ValueError(provider)


def save_provider(provider: str, key: str):
    """Valida la clave consultando los modelos y, si funciona, la guarda."""
    models = fetch_models(provider, key)
    if not models:
        raise RuntimeError("La clave funciona, pero no se encontraron modelos de texto disponibles.")
    set_key(provider, key)
    cfg = _load_cfg(); cfg[provider] = {"models": models}; _save_cfg(cfg)
    return models


def refresh_models():
    """Vuelve a consultar los modelos de los proveedores con clave (silencioso)."""
    for p in PROVIDERS:
        key = get_key(p)
        if not key:
            continue
        try:
            models = fetch_models(p, key)
            if models:
                cfg = _load_cfg(); cfg[p] = {"models": models}; _save_cfg(cfg)
        except Exception:
            pass


# ── AWS Bedrock ──────────────────────────────────────────────────────────────
# Las tres credenciales van al Llavero; la región (no es secreta) a providers.json.

_AWS_SECRETS = {"access_key": "aws_access_key", "secret_key": "aws_secret_key",
                "api_key": "aws_api_key"}
_LEGACY_AWS = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".aws_config.json")


def load_aws() -> dict:
    migrate_legacy_aws()
    out = {k: get_key(acc) for k, acc in _AWS_SECRETS.items()}
    out["region"] = _load_cfg().get("aws", {}).get("region") or "us-east-1"
    return out


def save_aws(access_key="", secret_key="", region="us-east-1", api_key=""):
    vals = {"access_key": access_key, "secret_key": secret_key, "api_key": api_key}
    for k, acc in _AWS_SECRETS.items():
        v = (vals.get(k) or "").strip()
        if v:
            set_key(acc, v)
        else:
            _delete_secret(acc)
    cfg = _load_cfg(); cfg["aws"] = {"region": (region or "us-east-1").strip()}; _save_cfg(cfg)


def _delete_secret(account):
    if sys.platform == "darwin":
        subprocess.run(["security", "delete-generic-password", "-s", KEYCHAIN_SERVICE,
                        "-a", account], capture_output=True)
    else:
        d = _read_fallback(); d.pop(account, None); _write_fallback(d)


def migrate_legacy_aws():
    """Pasa .aws_config.json (texto plano en la carpeta del proyecto) al Llavero.
    El archivo se borra solo si cada valor se puede volver a leer del Llavero."""
    if not os.path.exists(_LEGACY_AWS):
        return False
    try:
        with open(_LEGACY_AWS) as f:
            old = json.load(f)
    except (OSError, ValueError):
        return False
    save_aws(old.get("access_key", ""), old.get("secret_key", ""),
             old.get("region", "us-east-1"), old.get("api_key", ""))
    ok = all(get_key(acc) == (old.get(k) or "").strip()
             for k, acc in _AWS_SECRETS.items())
    if ok:
        os.remove(_LEGACY_AWS)
    return ok
