from __future__ import annotations

import os
import re
import json
import statistics
from pathlib import Path
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

URL = "https://www.kufar.by/l/r~gomel/mobilnye-telefony/mt~apple-iphone-15-pro"
STATE_FILE = BASE_DIR / "seen_ads.json"
DISCOUNT_THRESHOLD = 0.18  # Выгодно, если цена ниже медианы на 18%+
ALLOWED_STORAGES = {"256GB", "512GB", "1TB"}

STOP_WORDS = [
    "запчаст", "дефект", "разбит", "трещин", "экран", "дисплей",
    "face id", "фейс", "icloud", "mdm", "реф", "восстановлен",
    "рассроч", "trade-in", "трейд"
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}


def is_exact_15_pro(text: str) -> bool:
    t = text.lower()
    has_15_pro = bool(re.search(r"\b15\s*pro\b", t)) or "iphone 15 pro" in t
    is_pro_max = bool(re.search(r"\bpro\s*max\b", t)) or "про макс" in t
    return has_15_pro and not is_pro_max


def is_gomel_only(text: str) -> bool:
    t = text.lower()
    other_places = [
        "гомельский район", "мозыр", "речиц", "житкович", "светлогорск",
        "жлобин", "рогачев", "минск", "брест", "гродно", "витебск", "могилев"
    ]
    if any(place in t for place in other_places):
        return False
    return "гомель" in t


def detect_storage(text: str) -> str | None:
    t = text.lower()
    if re.search(r"\b1\s*tb\b|\b1024\s*(gb|гб)?\b", t):
        return "1TB"
    if re.search(r"\b512\s*(gb|гб)?\b", t):
        return "512GB"
    if re.search(r"\b256\s*(gb|гб)?\b", t):
        return "256GB"
    return None


def parse_price_byn(text: str) -> float | None:
    cleaned = re.sub(r"[^\d.,]", "", text).replace(",", ".")
    parts = cleaned.split(".")
    if len(parts) > 2:
        cleaned = "".join(parts[:-1]) + "." + parts[-1]
    try:
        val = float(cleaned)
        return val if 500 <= val <= 10000 else None
    except ValueError:
        return None


def has_stop_words(text: str) -> bool:
    t = text.lower()
    return any(word in t for word in STOP_WORDS)


def fetch_listings() -> list[dict]:
    resp = requests.get(URL, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    items = []
    for link in soup.select("a[href*='/vi/']"):
        href = link.get("href", "")
        match_id = re.search(r"/vi/[^/]+/(\d+)", href)
        if not match_id:
            continue

        ad_id = match_id.group(1)
        full_url = href if href.startswith("http") else f"https://www.kufar.by{href}"
        text_block = link.get_text(" ", strip=True)

        if not is_exact_15_pro(text_block):
            continue
        if not is_gomel_only(text_block):
            continue

        storage = detect_storage(text_block)
        if storage not in ALLOWED_STORAGES:
            continue

        price = parse_price_byn(text_block)
        if not price:
            continue

        items.append({
            "id": ad_id,
            "title": text_block[:160],
            "price": price,
            "storage": storage,
            "url": full_url,
        })

    unique = {item["id"]: item for item in items}
    return list(unique.values())


def send_telegram(message: str) -> None:
    token = os.environ["TG_BOT_TOKEN"]
    chat_id = os.environ["TG_CHAT_ID"]
    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    requests.post(
        api_url,
        json={
            "chat_id": chat_id,
            "text": message,
            "disable_web_page_preview": False,
        },
        timeout=15,
    ).raise_for_status()


def main() -> None:
    seen = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    listings = fetch_listings()
    if not listings:
        print("Подходящих объявлений не найдено (или изменилась верстка Kufar).")
        return

    by_storage: dict[str, list[float]] = {}
    for item in listings:
        by_storage.setdefault(item["storage"], []).append(item["price"])

    medians = {
        k: statistics.median(v)
        for k, v in by_storage.items()
        if len(v) >= 2
    }
    fallback_median = statistics.median([x["price"] for x in listings])

    for item in listings:
        ad_id = item["id"]
        price = item["price"]
        prev_price = seen.get(ad_id)

        if prev_price is not None and price >= prev_price:
            continue

        if has_stop_words(item["title"]):
            seen[ad_id] = price
            continue

        ref_price = medians.get(item["storage"], fallback_median)
        target_price = ref_price * (1 - DISCOUNT_THRESHOLD)

        if price <= target_price:
            diff_pct = round((1 - price / ref_price) * 100)
            msg = (
                f"🔥 Гомель | iPhone 15 Pro {item['storage']} (-{diff_pct}% от медианы ~{int(ref_price)} р.)\n"
                f"Цена: {int(price)} р.\n"
                f"{item['title']}\n"
                f"{item['url']}"
            )
            send_telegram(msg)

        seen[ad_id] = price

    STATE_FILE.write_text(json.dumps(seen, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Отобрано лотов (Гомель, 15 Pro, 256 ГБ+): {len(listings)}")


if __name__ == "__main__":
    main()
