#!/usr/bin/env python3
"""
Cinematica.uz kuzatuvchi: "Avengers: Doomsday" filmi saytda paydo bo'lsa va
bilet (seans) sotuvga chiqsa, Telegram orqali darhol xabar beradi.

Ishlatish:
  python monitor.py --test        # Telegram ishlayotganini tekshirish
  python monitor.py               # bir marta tekshirish (GitHub Actions shuni chaqiradi)
  python monitor.py --loop        # o'z kompyuter/serveringizda doimiy ishlatish (har 3 daqiqada)
  python monitor.py --debug       # nima ko'rinayotganini out/ papkaga yozadi

Sozlamalar (muhit o'zgaruvchilari):
  TELEGRAM_BOT_TOKEN   BotFather bergan token
  TELEGRAM_CHAT_IDS    chat id (bir nechta bo'lsa vergul bilan: "123,456")
  KEYWORDS             qo'shimcha qidiriladigan so'zlar (standart ro'yxatga qo'shiladi)
  SITE_URL             standart https://cinematica.uz/
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

SITE_URL = os.getenv("SITE_URL", "https://cinematica.uz/")
# Saytda nomlar qisqartirib yoziladi ("Мстители: Суд..."), shuning uchun qisqa o'zaklar ham bor.
DEFAULT_KEYWORDS = "doomsday"  # faqat "Avengers: Doomsday ( ENG)" kuzatiladi; rus tilidagi "Мстители: Доктор Дум" emas
KEYWORDS = sorted({
    k.strip().lower()
    for k in (DEFAULT_KEYWORDS + "," + os.getenv("KEYWORDS", "")).split(",")
    if k.strip()
})
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_IDS = [c.strip() for c in os.getenv("TELEGRAM_CHAT_IDS", "").split(",") if c.strip()]
STATE_PATH = Path(os.getenv("STATE_FILE", "state.json"))
OUT_DIR = Path("out")
LOOP_SECONDS = int(os.getenv("LOOP_SECONDS", "30"))
HEARTBEAT_HOURS = float(os.getenv("HEARTBEAT_HOURS", "8"))
TICKET_ALERT_REPEATS = 12  # tekshiruv tezlashgani uchun ko'proq takror (~15 daqiqa)

BUY_WORDS = [
    "купить билет", "купить", "выбрать место", "забронировать",
    "sotib olish", "bilet olish", "chipta", "buy ticket", "book now",
]
SESSION_KEY_RE = re.compile(r"session|seance|seans|showtime|schedule|sеанс|расписан", re.I)
TIME_RE = re.compile(r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)")


# --------------------------------------------------------------------------
# Aniqlash mantig'i (brauzersiz, sinash oson)
# --------------------------------------------------------------------------
def has_keyword(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in KEYWORDS)


def snippet(text: str, width: int = 160) -> str:
    t = text or ""
    low = t.lower()
    for k in KEYWORDS:
        i = low.find(k)
        if i != -1:
            s = t[max(0, i - width // 2): i + width // 2]
            return re.sub(r"\s+", " ", s).strip()
    return ""


def _nonempty(v) -> bool:
    return bool(v) and v not in ("null", "[]", "{}", "0")


def json_has_sessions(node) -> bool:
    """JSON ichida bo'sh bo'lmagan 'sessions/seans/showtimes/schedule' kalitlari bormi."""
    if isinstance(node, dict):
        for k, v in node.items():
            if SESSION_KEY_RE.search(str(k)) and _nonempty(v):
                return True
            if json_has_sessions(v):
                return True
    elif isinstance(node, list):
        return any(json_has_sessions(x) for x in node)
    return False


def movie_nodes(node, out=None):
    """Matni kalit so'zni o'z ichiga olgan eng chuqur dict'larni (film obyektlarini) yig'adi."""
    if out is None:
        out = []
    if isinstance(node, dict):
        child_hit = False
        for v in node.values():
            if isinstance(v, (dict, list)):
                before = len(out)
                movie_nodes(v, out)
                child_hit = child_hit or len(out) > before
        if not child_hit:
            flat = json.dumps(node, ensure_ascii=False)
            if has_keyword(flat):
                out.append(node)
    elif isinstance(node, list):
        for x in node:
            movie_nodes(x, out)
    return out


def parse_json_bodies(bodies):
    parsed = []
    for url, text in bodies:
        try:
            parsed.append((url, json.loads(text)))
        except Exception:
            pass
    return parsed


def evaluate(home, movie):
    """
    home / movie: {"text": str, "bodies": [(url, text)], "url": str} yoki None.
    Natija: {"listed": bool, "tickets": bool, "evidence": str, "reason": str}
    """
    listed = False
    evidence = ""
    for src in (home, movie):
        if not src:
            continue
        if has_keyword(src["text"]) or any(has_keyword(b[1]) for b in src["bodies"]):
            listed = True
            evidence = evidence or snippet(src["text"]) or next(
                (snippet(b[1]) for b in src["bodies"] if has_keyword(b[1])), ""
            )

    tickets, reason = False, ""

    # 1) Bosh sahifadagi JSON: film obyekti ichida seanslar bormi
    if home:
        for url, data in parse_json_bodies(home["bodies"]):
            for node in movie_nodes(data):
                if json_has_sessions(node):
                    tickets, reason = True, f"API javobida film seanslari bor ({url})"
                    break
            if tickets:
                break

    # 2) Film sahifasi: JSON da seanslar yoki matnda vaqt + "sotib olish" tugmasi
    if not tickets and movie:
        for url, data in parse_json_bodies(movie["bodies"]):
            if json_has_sessions(data):
                tickets, reason = True, f"Film sahifasi API sida seanslar bor ({url})"
                break
        if not tickets:
            # Film sahifasida seans vaqt tugmalari (10:50, 14:00 ...) paydo bo'ladi
            times = TIME_RE.findall(movie["text"])
            if len(times) >= 1:
                tickets, reason = True, f"Film sahifasida seans vaqtlari paydo bo'ldi ({', '.join(times[:5])})"

    return {"listed": listed, "tickets": tickets, "evidence": evidence, "reason": reason}


# --------------------------------------------------------------------------
# Telegram
# --------------------------------------------------------------------------
def tg_send(text: str, photo: Path | None = None, animation: Path | None = None, silent: bool = False) -> bool:
    if not BOT_TOKEN or not CHAT_IDS:
        print("!! TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_IDS o'rnatilmagan", file=sys.stderr)
        return False
    ok = True
    for chat in CHAT_IDS:
        try:
            quiet = {"disable_notification": "true"} if silent else {}
            if animation and animation.exists():
                with animation.open("rb") as f:
                    r = requests.post(
                        f"https://api.telegram.org/bot{BOT_TOKEN}/sendAnimation",
                        data={"chat_id": chat, "caption": text[:1000], **quiet},
                        files={"animation": f},
                        timeout=60,
                    )
            elif photo and photo.exists():
                with photo.open("rb") as f:
                    r = requests.post(
                        f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto",
                        data={"chat_id": chat, "caption": text[:1000]},
                        files={"photo": f},
                        timeout=30,
                    )
            else:
                r = requests.post(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                    data={"chat_id": chat, "text": text, "disable_web_page_preview": "true"},
                    timeout=30,
                )
            if not r.ok:
                ok = False
                print(f"!! Telegram xatosi ({chat}): {r.status_code} {r.text[:200]}", file=sys.stderr)
        except Exception as e:
            ok = False
            print(f"!! Telegram yuborilmadi ({chat}): {e}", file=sys.stderr)
    return ok


# --------------------------------------------------------------------------
# Brauzer orqali sahifani olish
# --------------------------------------------------------------------------
def load(page, url, shot: Path | None = None, click_tabs=False):
    responses = []
    page.on(
        "response",
        lambda r: responses.append(r)
        if r.request.resource_type in ("xhr", "fetch") else None,
    )
    # "networkidle" ga umuman tayanmaymiz (sayt doimiy so'rov yuborib tursa hech qachon bo'lmaydi):
    # sahifa asosiy qismi yuklansa yetadi, keyin tarmoq tinchishini cheklangan vaqt kutamiz.
    page.goto(url, wait_until="domcontentloaded", timeout=90000)
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except Exception:
        pass
    page.wait_for_timeout(3000)  # kech yuklanadigan kontent uchun
    if click_tabs:
        # "Скоро на экранах" (tez orada) bo'limini ochib, uning ichini ham yuklaymiz
        for label in ("Скоро на экранах", "Tez orada", "Coming soon"):
            try:
                page.get_by_text(label, exact=False).first.click(timeout=3000)
                page.wait_for_timeout(2000)
                break
            except Exception:
                pass
    bodies = []
    for r in responses:
        try:
            ct = r.headers.get("content-type", "")
            if "json" in ct or "text" in ct:
                bodies.append((r.url, r.text()))
        except Exception:
            pass
    if shot:
        try:
            page.screenshot(path=str(shot), full_page=True)
        except Exception:
            pass
    # Yashirin bo'limlar va qisqartirilmagan nomlar (title/alt) ham olinadi
    try:
        extra = page.evaluate(
            """() => {
              const b = document.body.cloneNode(true);
              b.querySelectorAll('script,style,noscript').forEach(e => e.remove());
              const attrs = [...document.querySelectorAll('[title],img[alt]')]
                .map(e => (e.title||'') + ' ' + (e.alt||'')).join('\\n');
              return b.textContent + '\\n' + attrs;
            }"""
        )
    except Exception:
        extra = ""
    return {"url": page.url, "text": page.inner_text("body") + "\n" + extra, "bodies": bodies}


def find_movie_links(page, limit=8):
    """Kalit so'zga mos BARCHA film havolalarini topadi (masalan rus va ingliz tilidagi alohida sahifalar)."""
    try:
        links = page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => ({href: e.href, text: (e.innerText || '') + ' ' + (e.title || '') + ' ' + "
            "((e.querySelector('img') || {}).alt || '')}))"
        )
    except Exception:
        return []
    found, seen = [], set()
    for l in links:
        if (has_keyword(l["text"]) or has_keyword(l["href"])) and l["href"] not in seen:
            seen.add(l["href"])
            found.append(l["href"])
    movies = [h for h in found if "/movies/" in h]
    return (movies or found)[:limit]


def page_title(text, fallback):
    for line in (text or "").split("\n"):
        line = line.strip()
        if line and len(line) < 80 and has_keyword(line):
            return line
    return fallback


def run_check(debug=False):
    from playwright.sync_api import sync_playwright

    OUT_DIR.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox"])
        ctx = browser.new_context(
            locale="ru-RU",
            viewport={"width": 1366, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
        )
        page = ctx.new_page()
        home = load(page, SITE_URL, OUT_DIR / "home.png", click_tabs=True)
        links = find_movie_links(page)
        movies = []
        for i, link in enumerate(links):
            try:
                mpage = ctx.new_page()
                m = load(mpage, link, OUT_DIR / f"movie_{i}.png")
                mpage.close()
                movies.append((link, m, OUT_DIR / f"movie_{i}.png"))
            except Exception as e:
                print(f"!! {link} ochilmadi: {e}", file=sys.stderr)
        browser.close()

    home_res = evaluate(home, None)
    ticket_pages, listed = [], home_res["listed"]
    if home_res["tickets"]:
        ticket_pages.append({"link": SITE_URL, "title": "bosh sahifa", "reason": home_res["reason"], "shot": OUT_DIR / "home.png"})
    for link, m, shot in movies:
        r = evaluate(None, m)
        listed = listed or r["listed"]
        if r["tickets"]:
            ticket_pages.append({"link": link, "title": page_title(m["text"], link), "reason": r["reason"], "shot": shot})
    movie = movies[0][1] if movies else None
    result = {
        "listed": listed,
        "tickets": bool(ticket_pages),
        "ticket_pages": ticket_pages,
        "evidence": home_res["evidence"],
        "reason": "; ".join(f"{t['title']}: {t['reason']}" for t in ticket_pages),
        "link": links[0] if links else SITE_URL,
        "links": links,
    }
    if debug:
        (OUT_DIR / "home.txt").write_text(home["text"], encoding="utf-8")
        (OUT_DIR / "home_api_urls.txt").write_text("\n".join(u for u, _ in home["bodies"]), encoding="utf-8")
        for i, (lk, m, _) in enumerate(movies):
            (OUT_DIR / f"movie_{i}.txt").write_text(f"{lk}\n\n{m['text']}", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        print("API so'rovlari:", *[u for u, _ in home["bodies"]], sep="\n  ")
    return result


# --------------------------------------------------------------------------
# Holat va asosiy oqim
# --------------------------------------------------------------------------
def load_state():
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {"listed_notified": False, "ticket_alerts": 0, "fails": 0, "fail_notified": False, "last_heartbeat": 0}


def save_state(s):
    STATE_PATH.write_text(json.dumps(s))


def once(debug=False):
    st = load_state()
    now = time.time()
    try:
        res = run_check(debug)
        st["fails"] = 0
        if st.get("fail_notified"):
            tg_send("✅ Kuzatuvchi yana ishlayapti, sayt ochilmoqda.")
            st["fail_notified"] = False
    except Exception as e:
        st["fails"] = st.get("fails", 0) + 1
        print(f"!! Tekshiruvda xato: {e}", file=sys.stderr)
        if st["fails"] >= 6 and not st.get("fail_notified"):
            tg_send(f"⚠️ Kuzatuvchi cinematica.uz ni 6 marta ketma-ket ocha olmadi.\nXato: {str(e)[:300]}")
            st["fail_notified"] = True
        save_state(st)
        return

    stamp = datetime.now(timezone.utc).strftime("%H:%M UTC")
    print(f"[{stamp}] listed={res['listed']} tickets={res['tickets']} {res['reason']}")

    if res["tickets"]:
        alerts = st.setdefault("alerts", {})
        for t in res["ticket_pages"]:
            n = alerts.get(t["link"], 0)
            if n < TICKET_ALERT_REPEATS:
                alerts[t["link"]] = n + 1
                tg_send(
                    f"🚨🎟 BILETLAR CHIQDI! {t['title']}\n"
                    f"{t['reason']}\n\nDARHOL OLING: {t['link']}\n"
                    f"(Ogohlantirish {n + 1}/{TICKET_ALERT_REPEATS})",
                    t["shot"],
                )
        st["listed_notified"] = True
    elif res["listed"] and not st["listed_notified"]:
        st["listed_notified"] = True
        tg_send(
            "👀 Avengers filmi cinematica.uz da PAYDO BO'LDI, lekin seans/bilet hali aniqlanmadi.\n"
            f"Kuzatilayotgan sahifalar:\n" + "\n".join(res["links"]) + f"\n\n«{res['evidence']}»\n\n"
            "Men kuzatishda davom etaman, bilet aniqlansa alohida xabar beraman.",
            OUT_DIR / "home.png",
        )

    # Har HEARTBEAT_HOURS soatda "tirikman" GIF xabari (ovozsiz)
    if now - st.get("last_heartbeat", 0) > HEARTBEAT_HOURS * 3600:
        st["last_heartbeat"] = now
        tg_send(
            "💚 Kuzatuvchi ishlayapti. Hozircha: " + (
                "film ro'yxatda, bilet yo'q" if res["listed"] and not res["tickets"]
                else "film hali saytda yo'q"),
            animation=Path(__file__).with_name("heartbeat.gif"),
            silent=True,
        )
    save_state(st)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--loop-for", type=int, default=0, help="shuncha soniya davomida har LOOP_SECONDS da tekshiradi")
    a = ap.parse_args()

    if a.test:
        ok = tg_send("✅ Test: Telegram ulanishi ishlayapti. Kuzatuvchi tayyor.")
        sys.exit(0 if ok else 1)
    if a.loop_for:
        end = time.time() + a.loop_for
        while True:
            once(a.debug)
            if time.time() + LOOP_SECONDS >= end:
                break
            time.sleep(LOOP_SECONDS)
        return
    if a.loop:
        while True:
            once(a.debug)
            time.sleep(LOOP_SECONDS)
    once(a.debug)


if __name__ == "__main__":
    main()
