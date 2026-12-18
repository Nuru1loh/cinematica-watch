# Cinematica kuzatuvchi (Avengers: Doomsday)

Har 5 daqiqada cinematica.uz ni brauzerda ochadi. Film paydo bo'lsa yoki bilet (seans) chiqsa, Telegramga xabar yuboradi. Bepul, kompyuteringiz yoqilgan bo'lishi shart emas (GitHub Actions serverida ishlaydi).

## 1. Telegram bot (3 daqiqa)
1. Telegramda **@BotFather** ga `/newbot` yozing, nom bering. U **token** beradi (`123456:ABC...`).
2. O'zingiz yaratgan botga kirib **Start** bosing. Do'stingiz ham xuddi shu botga kirib **Start** bossin.
3. Chat ID olish: **@userinfobot** ga `/start` yozing, u sizning `Id` raqamingizni beradi. Do'stingizdan ham shuni so'rang.

## 2. GitHub ga joylash
1. github.com da akkaunt oching, **yangi repository** yarating. Nomi `cinematica-watch`, turi **Public** (Public bo'lsa Actions cheksiz bepul).
   Token Secrets da saqlanadi, kodda ko'rinmaydi.
2. Shu papkadagi hamma fayllarni (`monitor.py`, `requirements.txt`, `.github/` papkasi) yuklang (Add file → Upload files). `.github` papka nomini aynan shunday saqlang.
3. Repo → **Settings → Secrets and variables → Actions → New repository secret**:
   - `TELEGRAM_BOT_TOKEN` = BotFather tokeni
   - `TELEGRAM_CHAT_IDS` = `111111111,222222222` (siz va do'stingizning ID lari, vergul bilan)
4. **Actions** bo'limiga o'ting, workflow'larni yoqing, `cinematica-watch` → **Run workflow**.
   Telegramga "💚 Kuzatuvchi ishlayapti" xabari kelsa, hammasi joyida.

Telegramni tekshirish uchun (ixtiyoriy): `python monitor.py --test`

## 3. Muhim: birinchi sinov
Sayt qanday tuzilganini men sandboxdan ko'ra olmadim (cinematica.uz u yerdan ochilmaydi), shuning uchun:
- Run workflow dan keyin **Actions → ishga tushgan run → Artifacts → debug** ni yuklab oling. Ichida `home.png` (bot ko'rgan sahifa) va `home_api_urls.txt` bor.
  Skrinshotda saytning afishasi to'g'ri ko'rinsa, hammasi ishlayapti.
  Bo'sh yoki xato sahifa bo'lsa, menga shu fayllarni yuboring, sozlab beraman.
- Film nomi saytda boshqacha yozilgan bo'lishi mumkin (masalan o'zbekcha). Standart so'zlar: `doomsday`, `судный день`, `qiyomat`.
  O'zgartirish: Settings → Secrets and variables → Actions → **Variables** → `KEYWORDS` = `doomsday,судный день,qasoskorlar` kabi.

## Qanday xabarlar keladi
- 👀 **Film paydo bo'ldi**, lekin seans hali yo'q (bir marta).
- 🚨 **Biletlar chiqdi** (seans va vaqtlar topildi). Har 5 daqiqada 8 martagacha takrorlanadi, o'tkazib yubormang.
- 💚 Sutkada bir marta "ishlayapti" xabari. Bu xabar to'xtasa, kuzatuvchi buzilgan.
- ⚠️ Sayt ketma-ket 6 marta ochilmasa ogohlantirish.

## Cheklovlar
- GitHub cron'i ba'zan 5-15 daqiqa kechikadi. Bu odatda yetarli, lekin soniyama-soniya emas.
- Bilet aniqlash evristik: saytning API javobida seanslar yoki film sahifasida vaqt (19:30) va "Купить билет" tugmasi bo'lsa signal beradi. Sayt tuzilishi o'zgarsa, 👀 xabari baribir keladi.
- Public repoda 60 kun faolsiz bo'lsa GitHub jadvalni o'chiradi, bizga 3 hafta yetadi.

## Variant: o'z kompyuter/serveringizda
```
pip install -r requirements.txt && playwright install chromium
export TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_IDS=...
python monitor.py --loop      # har 3 daqiqada
```
