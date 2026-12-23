# WhatsApp

## Qué se puede usar

| Opción | Estado |
|---|---|
| **WhatsApp Business Cloud API (Meta)** | **Soportada** (`channels/whatsapp.py`). Oficial. |
| WhatsApp Web no oficial (whatsapp-web.js, Baileys, etc.) | **No recomendada ni incluida.** Viola los términos de WhatsApp y puede hacer que bloqueen el número. |
| Twilio WhatsApp | Posible como alternativa (cambia el formato del webhook); no incluida. |

## Cómo se arma (Cloud API)

1. Cuenta de desarrollador en [developers.facebook.com](https://developers.facebook.com), crear una app tipo *Business* y sumarle el producto **WhatsApp**.
2. Meta da un **número de prueba** y un token temporal para empezar sin verificar tu empresa. Anotá el *Phone number ID*.
   En producción necesitás un número propio y verificar el negocio.
3. Variables: `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET` (Configuración de la app → Básica),
   `WHATSAPP_VERIFY_TOKEN` (una frase que elegís) y `ALLOWED_CHAT_IDS` (tu número, ej. `5491155551234`).
4. Arrancá `python -m ada_hub_bots --channel whatsapp --sink json --port 8080`.
5. Publicá el puerto por **HTTPS** (en pruebas: `cloudflared tunnel --url http://localhost:8080` o `ngrok http 8080`).
6. En el panel de Meta → WhatsApp → Configuración: URL de devolución de llamada = tu URL pública, token de verificación = `WHATSAPP_VERIFY_TOKEN`,
   y suscribite al campo **messages**.

## Detalles que importan

- **Firma**: cada POST trae `X-Hub-Signature-256` (HMAC-SHA256 del cuerpo con el *app secret*). El bot lo verifica y rechaza lo que no coincide.
  Por eso `WHATSAPP_APP_SECRET` es obligatorio.
- **Ventana de 24 h**: podés responder texto libre y botones hasta 24 h después del último mensaje de la persona. Como el bot solo responde a lo que
  le escribís, no necesitás plantillas aprobadas.
- **Botones**: máximo 3 y títulos de hasta 20 caracteres (el bot usa 2: Guardar / Cancelar).
- **Audios**: llegan como nota de voz; el bot descarga el archivo con tu token y lo transcribe en local (opcional, `faster-whisper`).
- **Reintentos**: si tardás en contestar, Meta reenvía el mensaje; el bot ignora los ids ya vistos.
- **Costos y límites**: dependen de Meta y cambian; revisá su tabla de precios vigente. Las conversaciones iniciadas por el usuario dentro
  de la ventana de servicio suelen estar incluidas, pero confirmalo.

## Identidad

En WhatsApp el id del chat es el número de teléfono. Si la persona adopta un nombre de usuario de WhatsApp, Meta puede omitir el número
y mandar un identificador propio (`from_user_id`); el bot ya lo usa como respaldo, pero habría que agregar ese id a `ALLOWED_CHAT_IDS`.
