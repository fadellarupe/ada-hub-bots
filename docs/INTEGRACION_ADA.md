# Integración con Hub ADA

Para que las operaciones lleguen al Hub ADA hace falta que **el hub exponga una API**. Hoy no la publica, y este proyecto no intenta
entrar con la sesión de nadie: no usa usuario/contraseña de Discord, ni cookies, ni automatiza el sitio. El login de Discord ocurre
**en el sitio de ADA** (OAuth2) y el bot recibe un token propio del hub.

El hub de referencia (`ada_hub_bots/reference_hub/`) implementa todo esto y sirve de guía; el contrato está en [openapi.yaml](openapi.yaml).

## Flujo de vinculación (una vez por persona)

```
Persona ──/vincular──▶ Bot ──POST /v1/links {channel, channel_user_id}──▶ Hub
                        ◀──────────── {code, url} ────────────────────────
Persona abre url ──▶ Hub: "Continuar con Discord" ──▶ discord.com/oauth2/authorize (scope identify, state)
Discord ──redirect con code + state──▶ Hub /auth/discord/callback
Hub: valida state, cambia code por access token (client_secret en el servidor), GET /users/@me → id de Discord
Hub: crea un token propio para esa persona y lo asocia al código
Persona toca "Ya vinculé" ▶ Bot ──GET /v1/links/{code}──▶ {status:"linked", token}   (se entrega una sola vez)
```

## Qué debe hacer el hub (checklist)

- Registrar una app de Discord con redirect `https://<hub>/auth/discord/callback`; el `client_secret` vive solo en el servidor.
- Verificar el `state` (aleatorio, de un solo uso, vence a los 10 min) antes de cambiar el `code`.
- Mapear el id de Discord a la cuenta del hub (en el hub real, a la cuenta que ya existe; el de referencia crea una fila de usuario).
- Emitir tokens de un solo permiso (`operations:write`), guardar solo su hash, vencimiento (90 días) y revocación. Mostrar "bots vinculados" en Ajustes.
- Validar cada operación del lado servidor, exigir `Idempotency-Key`, limitar la tasa, y registrar qué token creó cada operación.
- Servir todo por HTTPS.

## Operación

```json
{"side":"buy","price":1750,"usdtAmount":1000,"arsAmount":1750000,"asset":"USDT","platform":"binance","opType":"p2p",
 "counterparty":"Juan","paymentMethod":"mercadopago","feeType":"percent","feeValue":0.16,"ts":1797960600000,"source":"telegram"}
```

Es el esquema de operaciones del backup del hub. `feeType`: `none`, `percent`, `fixed_usdt`, `fixed_ars`. `ts` en epoch milisegundos.
`source` es informativo (permite mostrar qué entró por chat).

## Endpoints

| Método y ruta | Uso |
|---|---|
| `POST /v1/links` | crear código y URL de vinculación |
| `GET /v1/links/{code}` | estado; entrega el token una única vez |
| `POST /v1/operations` | crear operación (cabecera `Idempotency-Key`) |
| `DELETE /v1/operations/{id}` | deshacer |
| `GET /v1/operations` | listar las propias (extra del hub de referencia) |
| `GET /v1/summary/today` | resumen del día |
| `POST /v1/tokens/revoke` | revocar el token (extra del hub de referencia) |
