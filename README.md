# ada-hub-bots

Bots de **Telegram** y **WhatsApp** para cargar operaciones P2P (USDT/ARS) en el **Hub ADA**, con el login de **Discord** que el hub ya usa.
Incluye un **hub de referencia** que implementa el lado servidor, para que ADA vea el flujo completo y lo adapte.

```
persona ──"compré 1000 usdt a 1750 binance"──▶ bot ──resumen + [Guardar]──▶ persona
                                                bot ──POST /v1/operations (token propio)──▶ Hub ADA
```

## Cómo se maneja el login de Discord (lo importante)

El bot **nunca** ve la contraseña, cookies ni el token de Discord de nadie. El login ocurre en el sitio del hub, con OAuth2 (scope `identify`):

1. La persona escribe `/vincular` en el chat. El bot pide un código al hub y le manda un enlace.
2. Abre el enlace → el hub la lleva a Discord → autoriza → Discord vuelve al hub, que verifica quién es.
3. El hub emite un **token propio, de esa persona y con un solo permiso** (crear y borrar sus operaciones; vence a los 90 días, se puede revocar).
4. El bot lo recibe una única vez y lo usa en cada carga.

Detalle y endpoints: [docs/INTEGRACION_ADA.md](docs/INTEGRACION_ADA.md) y [docs/openapi.yaml](docs/openapi.yaml).

## Piezas

| Carpeta | Qué es | Para quién |
|---|---|---|
| `ada_hub_bots/` (parser, flow, channels, sinks) | Los bots | quien los corre |
| `ada_hub_bots/reference_hub/` | Hub de referencia (HTTP + SQLite + Discord OAuth2) | el equipo de ADA, como guía o para probar |

Sin dependencias externas (Python 3.10+). Audios opcionales con `faster-whisper`, que transcribe en la máquina local.

## Probar todo en local

```bash
cp .env.example .env     # completar DISCORD_CLIENT_ID / SECRET y el token del bot
# 1) Discord Developer Portal > tu app > OAuth2 > Redirects: http://127.0.0.1:8090/auth/discord/callback
python -m ada_hub_bots.reference_hub --port 8090
# 2) en otra terminal
python -m ada_hub_bots --channel consola      # o --channel telegram / whatsapp
```

En modo `consola` se prueba el flujo sin cuentas de Telegram ni WhatsApp: `/vincular`, abrir el enlace, escribir `l`, y cargar operaciones.

## Qué entiende el bot

`compré 1000 usdt a 1750 en binance, comisión 0,16%` · `vendí 500 a 1.760 bybit mercadopago con Juan` · `compré 300 a 1745 y vendí 300 a 1756 en bybit` ·
`venta 2k usdt por $3.500.000 ayer 14:30`. Siempre muestra un resumen y guarda solo al tocar **Guardar**. Comandos: `/vincular /deshacer /resumen /id /ayuda`.

## Capturas de órdenes de Binance (opcional)

Además de texto y audios, el bot puede leer la captura de «Orden completada» de Binance P2P: compra/venta, pesos, precio, USDT, comisión,
fecha, medio de pago y contraparte. Arma el mismo resumen y guarda solo al tocar **Guardar**; si los números no cierran
(pesos ≠ precio × USDT) lo avisa. Si la plataforma no es Binance, se escribe en el pie de foto (`Bybit`, `otc`).

Para activarlo, cada persona que corre el bot necesita su propia clave de Google Cloud Vision:

1. En [Google Cloud Console](https://console.cloud.google.com) elegí o creá un proyecto.
2. *APIs y servicios → Biblioteca → Cloud Vision API → Habilitar* (requiere facturación activa; Google suele incluir un cupo mensual gratis, revisá su tabla de precios).
3. *APIs y servicios → Credenciales → Crear credenciales → Clave de API*.
4. Editá la clave y, en *Restricciones de la API*, limitala a **Cloud Vision API**.
5. Poné la clave en tu `.env` como `GOOGLE_VISION_API_KEY=...` (el archivo está en `.gitignore`; nunca la subas al repositorio) y reiniciá el bot.
6. Mandale la captura al bot. Sin clave, el bot avisa que falta y sigue funcionando con texto y audios.

La clave solo se envía a `vision.googleapis.com`, en la cabecera `X-Goog-Api-Key`. Si se filtra, borrala y creá otra.

## Seguridad del hub de referencia

- Los tokens se guardan solo como hash SHA-256; el token se entrega una vez.
- `state` aleatorio por vinculación (anti-CSRF), códigos de un solo uso que vencen a los 10 min.
- Validación del lado servidor de cada operación (lado, números finitos y positivos, `ars ≈ precio × usdt`, fecha razonable, comisión).
- Idempotencia con `Idempotency-Key`, límite de 60 pedidos por minuto por token, un usuario no puede ver ni borrar operaciones de otro.
- **No es un hub de producción**: SQLite, un solo proceso, sin HTTPS propio (ponerlo detrás de un proxy TLS), sin pantalla de "bots vinculados". Sirve de guía.

## Límites

- El parser usa reglas, no IA: lo que no entiende, lo dice y no guarda.
- WhatsApp usa solo la API oficial de Meta ([docs/WHATSAPP.md](docs/WHATSAPP.md)).
- El Hub ADA real no publica esta API: hasta que ADA la implemente, el bot solo funciona contra el hub de referencia.

## Tests

```bash
python -m unittest discover -s tests -t .
```

MIT.
