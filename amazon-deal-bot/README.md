# Bot de ofertas de Amazon

Vigila el precio de los productos que elijas y te avisa por **Telegram** y/o
**correo** cuando bajan a tu precio objetivo. Cada aviso trae un enlace
**"Agregar al carrito"**: un clic y el producto ya está en tu carrito para pagar.

> **¿Por qué no compra solo?** Las compras automáticas van contra las
> condiciones de uso de Amazon y pueden hacer que te bloqueen la cuenta.
> Además, Amazon pide CAPTCHA y verificación en dos pasos, así que se
> rompen seguido. Este bot hace todo lo demás y tú solo confirmas el pago.

## 1. Requisitos

- Python 3.10 o más reciente
- Una cuenta de **Keepa** con acceso a la API (de pago, desde unos 19 €/mes):
  https://keepa.com/#!api. Keepa es un servicio legal de historial de precios
  de Amazon; así el bot no tiene que "raspar" la página de Amazon.

## 2. Instalación

```bash
cd amazon-deal-bot
python -m venv .venv
source .venv/bin/activate        # En Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Pruébalo sin API key (usa precios simulados):

```bash
python bot.py --demo
```

## 3. Configura tus productos

```bash
cp config.example.yaml config.yaml
```

Edita `config.yaml`:

- `marketplace`: `mx` (México), `es` (España), `com` (EE. UU.), etc.
- `products`: para cada producto pon:
  - `asin`: el código de 10 caracteres de la URL.
    Ej.: `https://www.amazon.com.mx/dp/B0BSHF7WHW` → `B0BSHF7WHW`
  - `target_price`: el bot avisa cuando el precio sea igual o menor a este valor
  - `name` (opcional): un nombre corto para el aviso

## 4. Configura los avisos

### Telegram (recomendado)

1. En Telegram, habla con **@BotFather**, envía `/newbot` y sigue los pasos.
   Te dará un **token** (algo como `123456:ABC-...`).
2. Abre el chat con tu nuevo bot y mándale cualquier mensaje.
3. Entra en `https://api.telegram.org/bot<TU_TOKEN>/getUpdates` en el navegador
   y busca `"chat":{"id": ...}`. Ese número es tu **chat id**.

### Correo (opcional)

Pon `email.enabled: true` en `config.yaml`. Con Gmail, crea una
"contraseña de aplicación" en https://myaccount.google.com/apppasswords
(necesitas tener activa la verificación en dos pasos).

### Variables de entorno

Las claves no van en `config.yaml`, se ponen como variables de entorno:

```bash
export KEEPA_API_KEY="tu_clave_de_keepa"
export TELEGRAM_BOT_TOKEN="123456:ABC-..."
export TELEGRAM_CHAT_ID="987654321"
# Solo si usas correo:
export SMTP_USER="tucorreo@gmail.com"
export SMTP_PASSWORD="contraseña_de_aplicación"
```

En Windows (PowerShell) usa `$env:KEEPA_API_KEY="..."`.

## 5. Ejecutar

```bash
python bot.py           # revisa cada N minutos (check_interval_minutes)
python bot.py --once    # una sola revisión
python bot.py -v        # más detalle (muestra los tokens de Keepa que te quedan)
```

Para que corra solo aunque cierres la terminal:

- **Linux/macOS (cron):** `crontab -e` y agrega
  `*/30 * * * * cd /ruta/amazon-deal-bot && .venv/bin/python bot.py --once >> bot.log 2>&1`
  (pon las variables `export` en el mismo comando o en un script).
- **Windows:** Programador de tareas → nueva tarea que ejecute
  `python bot.py --once` cada 30 minutos.
- **24/7 sin tu PC:** un servidor barato (VPS) o una Raspberry Pi con cron.

## Cómo funciona

1. Cada intervalo consulta a Keepa el precio actual de tus ASIN (toma el más
   barato entre el que vende Amazon y el nuevo de otros vendedores).
2. Si el precio ≤ objetivo, te avisa con el enlace al producto y el de
   "Agregar al carrito".
3. No repite el aviso del mismo producto salvo que baje aún más o pasen
   `realert_after_hours` horas (se guarda en `state.json`).

## Consejos

- Cada producto consultado gasta 1 token de Keepa. Con el plan básico
  (unos 20 tokens/minuto) puedes vigilar decenas de productos cada 30 minutos.
- Mira la gráfica de Keepa del producto para elegir un `target_price`
  realista (por ejemplo, el precio mínimo de los últimos 3 meses).
