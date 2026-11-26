# Política de seguridad

## Cómo reportar una vulnerabilidad

Si encuentras un problema de seguridad, **no abras un issue público**.
Repórtalo de forma privada desde la pestaña **Security → Report a vulnerability**
de este repositorio. Solo el autor puede ver el reporte.

Incluye, si puedes:
- qué parte de la app está afectada y cómo reproducir el problema,
- qué impacto podría tener (por ejemplo, exponer una API key o datos de un audio).

Recibirás una respuesta lo antes posible. Por favor, no publiques los detalles
hasta que exista una corrección.

## Manejo de credenciales en la app

- Las API keys (Anthropic, OpenAI, Gemini) y las credenciales de AWS se guardan en el
  **Llavero de macOS**, nunca en archivos del proyecto ni en el repositorio.
- Las transcripciones, los registros de la IA y la base de datos se quedan en la Mac
  del usuario y están excluidos por `.gitignore`.
- Si alguna vez subiste una clave por error, revócala de inmediato en el panel del
  proveedor: borrarla del historial no basta.
