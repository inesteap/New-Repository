#!/usr/bin/env python3
"""
Bot de ofertas de Amazon.

Vigila el precio de los productos que tú elijas (por ASIN) usando la API de
Keepa y te avisa por Telegram y/o correo cuando bajan a tu precio objetivo.
Cada aviso incluye un enlace "Agregar al carrito" para que compres con un clic.

Uso:
    python bot.py            # corre en bucle según check_interval_minutes
    python bot.py --once     # una sola revisión (útil para cron)
    python bot.py --demo     # prueba sin API key, con precios simulados
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import smtplib
import sys
import time
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

import requests
import yaml

BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "state.json"

# Código de tienda -> (dominio de Keepa, host de Amazon, moneda)
MARKETPLACES = {
    "com": (1, "www.amazon.com", "USD"),
    "co.uk": (2, "www.amazon.co.uk", "GBP"),
    "de": (3, "www.amazon.de", "EUR"),
    "fr": (4, "www.amazon.fr", "EUR"),
    "co.jp": (5, "www.amazon.co.jp", "JPY"),
    "ca": (6, "www.amazon.ca", "CAD"),
    "it": (8, "www.amazon.it", "EUR"),
    "es": (9, "www.amazon.es", "EUR"),
    "in": (10, "www.amazon.in", "INR"),
    "mx": (11, "www.amazon.com.mx", "MXN"),
}

log = logging.getLogger("amazon-deal-bot")


# --------------------------------------------------------------------------- #
# Modelos
# --------------------------------------------------------------------------- #
@dataclass
class Product:
    asin: str
    target_price: float
    name: str = ""


@dataclass
class PriceInfo:
    asin: str
    title: str
    price: float | None  # None = no disponible
    seller: str  # "Amazon" o "Terceros"


# --------------------------------------------------------------------------- #
# Configuración y estado
# --------------------------------------------------------------------------- #
def load_config(path: Path) -> dict:
    if not path.exists():
        sys.exit(
            f"No existe {path.name}. Copia config.example.yaml como config.yaml y edítalo."
        )
    with path.open(encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    if cfg.get("marketplace") not in MARKETPLACES:
        sys.exit(f"marketplace inválido. Opciones: {', '.join(MARKETPLACES)}")
    if not cfg.get("products"):
        sys.exit("No hay productos en config.yaml")
    return cfg


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log.warning("state.json dañado; se reinicia.")
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Fuentes de precios
# --------------------------------------------------------------------------- #
class KeepaSource:
    """Consulta precios actuales con la API oficial de Keepa (https://keepa.com/#!api)."""

    URL = "https://api.keepa.com/product"

    def __init__(self, api_key: str, domain: int):
        self.api_key = api_key
        self.domain = domain

    def fetch(self, asins: list[str]) -> dict[str, PriceInfo]:
        results: dict[str, PriceInfo] = {}
        # Keepa acepta hasta 100 ASIN por petición
        for i in range(0, len(asins), 100):
            chunk = asins[i : i + 100]
            resp = requests.get(
                self.URL,
                params={
                    "key": self.api_key,
                    "domain": self.domain,
                    "asin": ",".join(chunk),
                    "stats": 1,
                },
                timeout=30,
            )
            if resp.status_code == 429:
                raise RuntimeError("Keepa: sin tokens disponibles, espera un poco.")
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                raise RuntimeError(f"Keepa: {data['error']}")
            log.debug("Tokens restantes de Keepa: %s", data.get("tokensLeft"))

            for p in data.get("products", []):
                current = (p.get("stats") or {}).get("current") or []
                # Índice 0 = precio vendido por Amazon; 1 = nuevo más barato (terceros)
                amazon = current[0] if len(current) > 0 else -1
                new = current[1] if len(current) > 1 else -1
                candidates = [(v, s) for v, s in ((amazon, "Amazon"), (new, "Terceros")) if v and v > 0]
                if candidates:
                    cents, seller = min(candidates)
                    price = cents / 100
                else:
                    price, seller = None, "-"
                results[p["asin"]] = PriceInfo(
                    asin=p["asin"],
                    title=p.get("title") or p["asin"],
                    price=price,
                    seller=seller,
                )
        return results


class DemoSource:
    """Precios aleatorios alrededor del objetivo, para probar sin API key."""

    def __init__(self, products: list[Product]):
        self.targets = {p.asin: p for p in products}

    def fetch(self, asins: list[str]) -> dict[str, PriceInfo]:
        out = {}
        for a in asins:
            p = self.targets[a]
            price = round(p.target_price * random.uniform(0.85, 1.25), 2)
            out[a] = PriceInfo(a, p.name or f"Producto {a}", price, "Amazon")
        return out


# --------------------------------------------------------------------------- #
# Notificaciones
# --------------------------------------------------------------------------- #
def send_telegram(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        log.error("Faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID")
        return
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text, "parse_mode": "HTML",
              "disable_web_page_preview": False},
        timeout=20,
    )
    if not r.ok:
        log.error("Telegram respondió %s: %s", r.status_code, r.text)


def send_email(cfg: dict, subject: str, body: str) -> None:
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASSWORD")
    if not user or not password:
        log.error("Faltan SMTP_USER o SMTP_PASSWORD")
        return
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = cfg["to"]
    msg.set_content(body)
    with smtplib.SMTP(cfg.get("smtp_host", "smtp.gmail.com"), int(cfg.get("smtp_port", 587))) as s:
        s.starttls()
        s.login(user, password)
        s.send_message(msg)


def notify(cfg: dict, info: PriceInfo, product: Product, host: str, currency: str, demo: bool) -> None:
    product_url = f"https://{host}/dp/{info.asin}"
    cart_url = f"https://{host}/gp/aws/cart/add.html?ASIN.1={info.asin}&Quantity.1=1"
    name = product.name or info.title
    savings = product.target_price - info.price

    plain = (
        f"¡Oferta! {name}\n"
        f"Precio actual: {info.price:,.2f} {currency} (vendido por {info.seller})\n"
        f"Tu objetivo: {product.target_price:,.2f} {currency} "
        f"(te ahorras {savings:,.2f} extra)\n"
        f"Ver producto: {product_url}\n"
        f"Agregar al carrito: {cart_url}"
    )
    html = (
        f"🔥 <b>¡Oferta!</b> {name}\n"
        f"💰 <b>{info.price:,.2f} {currency}</b> (vendido por {info.seller})\n"
        f"🎯 Objetivo: {product.target_price:,.2f} {currency}\n"
        f'🔗 <a href="{product_url}">Ver producto</a> · '
        f'<a href="{cart_url}">Agregar al carrito</a>'
    )

    print("\n" + plain + "\n")
    if demo:
        return  # en modo demo solo se imprime

    notif = cfg.get("notifications", {})
    if notif.get("telegram", {}).get("enabled"):
        send_telegram(html)
    if notif.get("email", {}).get("enabled"):
        send_email(notif["email"], f"Oferta: {name} a {info.price:,.2f} {currency}", plain)


# --------------------------------------------------------------------------- #
# Lógica principal
# --------------------------------------------------------------------------- #
def should_alert(state: dict, asin: str, price: float, realert_hours: float) -> bool:
    prev = state.get(asin)
    if not prev:
        return True
    if price < prev["price"]:  # bajó todavía más
        return True
    return time.time() - prev["ts"] > realert_hours * 3600


def check_once(cfg: dict, source, products: list[Product], demo: bool) -> None:
    _, host, currency = MARKETPLACES[cfg["marketplace"]]
    state = load_state()
    by_asin = {p.asin: p for p in products}

    try:
        prices = source.fetch(list(by_asin))
    except Exception as e:  # noqa: BLE001
        log.error("No se pudieron obtener precios: %s", e)
        return

    for asin, product in by_asin.items():
        info = prices.get(asin)
        if not info or info.price is None:
            log.info("%s: sin precio disponible", product.name or asin)
            continue
        hit = info.price <= product.target_price
        log.info(
            "%s: %.2f %s (objetivo %.2f) %s",
            product.name or info.title[:40], info.price, currency,
            product.target_price, "✅ OFERTA" if hit else "",
        )
        if hit:
            if should_alert(state, asin, info.price, float(cfg.get("realert_after_hours", 24))):
                notify(cfg, info, product, host, currency, demo)
                state[asin] = {"price": info.price, "ts": time.time()}
        else:
            state.pop(asin, None)  # se reinicia para avisar en la próxima bajada

    if not demo:
        save_state(state)


def main() -> None:
    ap = argparse.ArgumentParser(description="Bot de ofertas de Amazon")
    ap.add_argument("--config", default=str(BASE_DIR / "config.yaml"))
    ap.add_argument("--once", action="store_true", help="Revisar una vez y salir")
    ap.add_argument("--demo", action="store_true", help="Precios simulados, sin API key")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    cfg_path = Path(args.config)
    if args.demo and not cfg_path.exists():
        cfg_path = BASE_DIR / "config.example.yaml"
    cfg = load_config(cfg_path)

    products = [
        Product(asin=str(p["asin"]).strip().upper(),
                target_price=float(p["target_price"]),
                name=p.get("name", ""))
        for p in cfg["products"]
    ]

    if args.demo:
        source = DemoSource(products)
    else:
        key = os.environ.get("KEEPA_API_KEY")
        if not key:
            sys.exit("Falta la variable de entorno KEEPA_API_KEY (o usa --demo).")
        source = KeepaSource(key, MARKETPLACES[cfg["marketplace"]][0])

    interval = max(5, int(cfg.get("check_interval_minutes", 30))) * 60
    while True:
        check_once(cfg, source, products, args.demo)
        if args.once or args.demo:
            break
        log.info("Próxima revisión en %d min", interval // 60)
        time.sleep(interval)


if __name__ == "__main__":
    main()
