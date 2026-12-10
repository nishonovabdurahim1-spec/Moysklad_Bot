"""
ai.py — AI provayderlari (Anthropic Claude / Google Gemini) uchun yagona so'rov qatlami.

Tanlash: AI_PROVIDER=anthropic|gemini (bo'sh bo'lsa: faqat GEMINI_API_KEY bo'lsa gemini, aks holda anthropic).
Kontent Anthropic formatida beriladi (text / image bloklari), Gemini uchun o'zi aylantiriladi.

Qo'shimcha: vaqtinchalik xatolarda (429, 5xx, tarmoq) qayta urinish; bir xil RASM so'rovi 1 soat ichida qayta yuborilmaydi
(kesh); foydalanuvchiga tushunarli xabarlar, logga aniq sabab.
"""
import asyncio
import hashlib
import json
import logging
import time

import aiohttp

import config

logger = logging.getLogger(__name__)
_TIMEOUT = aiohttp.ClientTimeout(total=90)
RETRY_DELAYS = (1.5, 4.0)                       # qayta urinishlar orasidagi kutish (soniya)
_RETRY_STATUS = {429, 500, 502, 503, 504}
_CACHE: dict[str, tuple[float, str]] = {}
_CACHE_TTL, _CACHE_MAX = 3600.0, 60
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class AIError(RuntimeError):
    """AI so'rovi bajarilmadi; matni foydalanuvchiga ko'rsatilishi mumkin."""


def provider() -> str:
    return config.ai_provider()


def model_name() -> str:
    return config.GEMINI_MODEL if provider() == "gemini" else config.ANTHROPIC_MODEL


def _anthropic(system: str, blocks: list[dict], max_tokens: int) -> tuple[str, dict, dict]:
    headers = {"x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    body = {"model": config.ANTHROPIC_MODEL, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": blocks}]}
    return config.ANTHROPIC_API_URL, headers, body


def _gemini(system: str, blocks: list[dict], max_tokens: int) -> tuple[str, dict, dict]:
    parts = []
    for b in blocks:
        if b.get("type") == "image":
            src = b["source"]
            parts.append({"inline_data": {"mime_type": src["media_type"], "data": src["data"]}})
        else:
            parts.append({"text": b.get("text", "")})
    headers = {"x-goog-api-key": config.GEMINI_API_KEY, "content-type": "application/json"}
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": max(max_tokens, 8192),
                                 "responseMimeType": "application/json"}}
    return GEMINI_URL.format(model=config.GEMINI_MODEL), headers, body


def _text_anthropic(data: dict) -> str:
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def _text_gemini(data: dict) -> str:
    if (data.get("promptFeedback") or {}).get("blockReason"):
        raise AIError("So'rov AI xizmati tomonidan bloklandi. Rasmni almashtirib ko'ring.")
    cands = data.get("candidates") or []
    if not cands:
        raise AIError("AI javob qaytarmadi. Qayta urinib ko'ring.")
    return "".join(p.get("text", "") for p in (cands[0].get("content") or {}).get("parts", []))


def _user_message(status: int, raw: str) -> str:
    low = raw.lower()
    if status in (401, 403) or "api key not valid" in low or "api_key_invalid" in low or "invalid x-api-key" in low:
        return "AI kaliti noto'g'ri yoki ruxsat yo'q. Render → Environment'dagi kalitni tekshiring."
    if status == 429 or "quota" in low or "credit balance" in low:
        return "AI xizmatida limit tugagan yoki band. Birozdan keyin qayta urinib ko'ring."
    if status == 404:
        return "AI modeli topilmadi. Render'dagi model nomini (GEMINI_MODEL / ANTHROPIC_MODEL) tekshiring."
    return "AI so'rovida xatolik yuz berdi."


async def _post(url: str, headers: dict, body: dict) -> tuple[int, str, str | None]:
    async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
        async with session.post(url, headers=headers, json=body) as resp:
            retry_after = (getattr(resp, "headers", None) or {}).get("Retry-After")
            return resp.status, await resp.text(), retry_after


async def ask(system: str, blocks: list[dict], max_tokens: int = 4096) -> str:
    """AI'ga so'rov yuboradi, javob MATNINI qaytaradi (JSON'ni chaqiruvchi ajratadi)."""
    prov = provider()
    key = config.GEMINI_API_KEY if prov == "gemini" else config.ANTHROPIC_API_KEY
    if not key:
        raise AIError(f"AI kaliti sozlanmagan ({'GEMINI_API_KEY' if prov == 'gemini' else 'ANTHROPIC_API_KEY'}). Render → Environment'ga qo'shing.")

    ck = None
    if any(b.get("type") == "image" for b in blocks):           # faqat rasm so'rovlari keshlanadi
        ck = hashlib.sha256(json.dumps([prov, model_name(), system, blocks], sort_keys=True).encode()).hexdigest()
        hit = _CACHE.get(ck)
        if hit and time.monotonic() - hit[0] < _CACHE_TTL:
            return hit[1]

    url, headers, body = (_gemini if prov == "gemini" else _anthropic)(system, blocks, max_tokens)
    status, raw = 0, ""
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            status, raw, retry_after = await _post(url, headers, body)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:  # noqa: UP041 (Python < 3.11 uchun)
            logger.warning("%s: aloqa xatosi (%s urinish): %s", prov, attempt + 1, e)
            if attempt < len(RETRY_DELAYS):
                await asyncio.sleep(RETRY_DELAYS[attempt])
                continue
            raise AIError("AI xizmati bilan aloqa o'rnatib bo'lmadi.") from e
        if status in _RETRY_STATUS and attempt < len(RETRY_DELAYS):
            try:
                wait = min(float(retry_after), 15.0) if retry_after else 0.0
            except ValueError:
                wait = 0.0
            logger.warning("%s: %s xato, qayta uriniladi (%s)", prov, status, attempt + 1)
            await asyncio.sleep(max(RETRY_DELAYS[attempt], wait))
            continue
        break

    if status >= 400:
        logger.error("%s API xato %s: %s", prov, status, raw[:500])
        raise AIError(_user_message(status, raw))
    try:
        data = json.loads(raw)
        text = (_text_gemini if prov == "gemini" else _text_anthropic)(data)
    except (ValueError, AttributeError, KeyError, TypeError) as e:
        logger.error("%s javobini o'qib bo'lmadi: %s | %s", prov, e, raw[:500])
        raise AIError("AI javobini o'qib bo'lmadi. Qayta urinib ko'ring.") from e
    if ck:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[ck] = (time.monotonic(), text)
    return text


_PNG_1PX = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


async def ping() -> str:
    """Ulanish va rasm qabul qilishini tekshiradi (/ai_test). Muvaffaqiyatli bo'lsa tavsif qaytaradi."""
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _PNG_1PX}},
              {"type": "text", "text": 'Rasmdagi rangni bitta so\'z bilan ayt. JSON qaytar: {"color": "..."}'}]
    text = await ask("Sen test yordamchisan. Faqat JSON qaytar.", blocks, max_tokens=200)
    if not text.strip():
        raise AIError("AI bo'sh javob qaytardi.")
    return f"{'Gemini' if provider() == 'gemini' else 'Claude'} ({model_name()}) ishlayapti, rasm qabul qiladi."
