"""
ai.py — AI provayderlari uchun yagona so'rov qatlami.

Provayderlar (kalitini Render → Environment'ga yozasiz):
  anthropic — Claude                      (ANTHROPIC_API_KEY, ANTHROPIC_MODEL)
  gemini    — Google AI Studio            (GEMINI_API_KEY, GEMINI_MODEL)
  openai    — ISTALGAN OpenAI-mos xizmat  (OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL):
              OpenAI, AnyModel, OpenRouter, Groq, Together, Mistral va hokazo. Model RASM qabul qila olishi kerak.

Tanlash: AI_PROVIDER=anthropic|gemini|openai (bo'sh bo'lsa: kaliti bor birinchisi).
Zaxira: AI_FALLBACK=auto (yoki "gemini,openai") — asosiy provayder ishlamasa keyingisiga o'tadi.
Kontent Anthropic formatida beriladi (text / image bloklari), qolganlari uchun o'zi aylantiriladi.

Qo'shimcha: vaqtinchalik xatolarda (429, 5xx, tarmoq) qayta urinish; bir xil RASM so'rovi 1 soat ichida qayta yuborilmaydi
(kesh); foydalanuvchiga tushunarli xabarlar, logga aniq sabab.
"""
import asyncio
import hashlib
import json
import logging
import time
from urllib.parse import urlparse

import aiohttp

import config

logger = logging.getLogger(__name__)
_TIMEOUT = aiohttp.ClientTimeout(total=90)
RETRY_DELAYS = (1.5, 4.0)                       # qayta urinishlar orasidagi kutish (soniya)
_RETRY_STATUS = {429, 500, 502, 503, 504}
_CACHE: dict[str, tuple[float, str]] = {}
_CACHE_TTL, _CACHE_MAX = 3600.0, 60
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_LABEL = {"anthropic": "Claude", "gemini": "Gemini", "openai": "OpenAI-mos"}
_MODEL_ENV = {"anthropic": "ANTHROPIC_MODEL", "gemini": "GEMINI_MODEL", "openai": "OPENAI_MODEL"}


class AIError(RuntimeError):
    """AI so'rovi bajarilmadi; matni foydalanuvchiga ko'rsatilishi mumkin."""


def provider() -> str:
    return config.ai_provider()


def model_name(prov: str | None = None) -> str:
    prov = prov or provider()
    return {"gemini": config.GEMINI_MODEL, "openai": config.OPENAI_MODEL}.get(prov, config.ANTHROPIC_MODEL)


def label(prov: str | None = None) -> str:
    prov = prov or provider()
    if prov == "openai":
        host = urlparse(config.OPENAI_BASE_URL).hostname or config.OPENAI_BASE_URL
        return f"{_LABEL[prov]} ({host})"
    return _LABEL.get(prov, prov)


# ---------------------------------------------------------------- so'rov shakllari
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


def _openai_url() -> str:
    base = config.OPENAI_BASE_URL.rstrip("/")
    if base.endswith("/chat/completions"):                 # foydalanuvchi to'liq manzilni yozib qo'ygan bo'lsa
        return base
    return base + "/chat/completions"


def _openai(system: str, blocks: list[dict], max_tokens: int) -> tuple[str, dict, dict]:
    parts = []
    for b in blocks:
        if b.get("type") == "image":
            src = b["source"]
            parts.append({"type": "image_url", "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}})
        else:
            parts.append({"type": "text", "text": b.get("text", "")})
    headers = {"Authorization": f"Bearer {config.OPENAI_API_KEY}", "content-type": "application/json"}
    # Rasmiy OpenAI yangi modellarda max_completion_tokens talab qiladi; boshqa shlyuzlar odatda max_tokens.
    official = (urlparse(config.OPENAI_BASE_URL).hostname or "") == "api.openai.com"
    body = {"model": config.OPENAI_MODEL,
            ("max_completion_tokens" if official else "max_tokens"): max(max_tokens, 4096),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": parts}]}
    return _openai_url(), headers, body


_BUILD = {"anthropic": _anthropic, "gemini": _gemini, "openai": _openai}


# ---------------------------------------------------------------- javobdan matn olish
def _text_anthropic(data: dict) -> str:
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def _text_gemini(data: dict) -> str:
    if (data.get("promptFeedback") or {}).get("blockReason"):
        raise AIError("So'rov AI xizmati tomonidan bloklandi. Rasmni almashtirib ko'ring.")
    cands = data.get("candidates") or []
    if not cands:
        raise AIError("AI javob qaytarmadi. Qayta urinib ko'ring.")
    return "".join(p.get("text", "") for p in (cands[0].get("content") or {}).get("parts", []))


def _text_openai(data: dict) -> str:
    choices = data.get("choices") or []
    if not choices:
        err = data.get("error")
        msg = err.get("message") if isinstance(err, dict) else err
        if msg:                                            # ba'zi shlyuzlar xatoni 200 bilan qaytaradi
            raise AIError(_user_message(400, json.dumps(data), "openai"))
        raise AIError("AI javob qaytarmadi. Qayta urinib ko'ring.")
    ch = choices[0]
    if ch.get("finish_reason") == "content_filter":
        raise AIError("So'rov AI xizmati tomonidan bloklandi. Rasmni almashtirib ko'ring.")
    content = (ch.get("message") or {}).get("content")
    if isinstance(content, list):                          # ba'zi xizmatlar matnni bo'laklab beradi
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


_TEXT = {"anthropic": _text_anthropic, "gemini": _text_gemini, "openai": _text_openai}


def _user_message(status: int, raw: str, prov: str = "anthropic") -> str:
    low = raw.lower()
    key_env, model_env = config.AI_KEY_ENV[prov], _MODEL_ENV[prov]
    if any(w in low for w in ("does not support image", "image input", "vision", "multimodal", "image_url", "unsupported image")) \
            and status in (400, 404, 415, 422):
        return f"Tanlangan model ({model_name(prov)}) rasm o'qiy olmaydi. Rasm qabul qiladigan (vision) model tanlang: {model_env}."
    if status in (401, 403) or "api key not valid" in low or "api_key_invalid" in low or "invalid x-api-key" in low \
            or "incorrect api key" in low:
        return f"AI kaliti noto'g'ri yoki ruxsat yo'q. Render → Environment'dagi {key_env} ni tekshiring."
    if status == 402 or "insufficient" in low or ("balance" in low and "credit" not in low):
        return "AI hisobida mablag' tugagan. Balansni to'ldiring yoki boshqa provayderga o'ting."
    if status == 429 or "quota" in low or "credit balance" in low:
        return "AI xizmatida limit tugagan yoki band. Birozdan keyin qayta urinib ko'ring."
    if status == 404:
        return f"AI modeli yoki manzili topilmadi. Render'dagi {model_env}" + (" va OPENAI_BASE_URL" if prov == "openai" else "") + " ni tekshiring."
    if status == 413:
        return "Rasm juda katta. Kichikroq (siqilgan) rasm yuboring."
    if "location is not supported" in low or "user location" in low:
        return (f"{label(prov)} sizning hududingizdan ishlamaydi (xizmat cheklovi, HTTP {status}). "
                "Boshqa xizmat kaliti kerak.")
    return f"AI so'rovida xatolik: {label(prov)} ({model_name(prov)}), HTTP {status}" + (f": {_detail(raw)}" if _detail(raw) else "")


def _detail(raw: str) -> str:
    """Xizmat qaytargan xato matni (qisqa, kalitlarsiz) — sababini foydalanuvchi ko'rsin."""
    msg = ""
    try:
        data = json.loads(raw)
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = str(err.get("message") or err.get("status") or "")
        elif err:
            msg = str(err)
        elif isinstance(data, dict):
            msg = str(data.get("message") or data.get("detail") or "")
    except (ValueError, AttributeError):
        msg = raw if raw and not raw.lstrip().startswith("<") else ""
    msg = " ".join(msg.split())[:180]
    try:
        import log_mask
        msg = log_mask.mask(msg)
    except Exception:
        pass
    return msg


async def _post(url: str, headers: dict, body: dict) -> tuple[int, str, str | None]:
    async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
        async with session.post(url, headers=headers, json=body) as resp:
            retry_after = (getattr(resp, "headers", None) or {}).get("Retry-After")
            return resp.status, await resp.text(), retry_after


async def _ask_one(prov: str, system: str, blocks: list[dict], max_tokens: int) -> str:
    """Bitta provayderga so'rov (qayta urinishlar bilan). Muvaffaqiyatsiz bo'lsa AIError."""
    if not config.ai_key(prov):
        raise AIError(f"AI kaliti sozlanmagan ({config.AI_KEY_ENV[prov]}). Render → Environment'ga qo'shing.")
    url, headers, body = _BUILD[prov](system, blocks, max_tokens)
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
        raise AIError(_user_message(status, raw, prov))
    try:
        return _TEXT[prov](json.loads(raw))
    except AIError:
        raise
    except (ValueError, AttributeError, KeyError, TypeError) as e:
        logger.error("%s javobini o'qib bo'lmadi: %s | %s", prov, e, raw[:500])
        raise AIError("AI javobini o'qib bo'lmadi. Qayta urinib ko'ring.") from e


async def ask(system: str, blocks: list[dict], max_tokens: int = 4096) -> str:
    """AI'ga so'rov yuboradi, javob MATNINI qaytaradi (JSON'ni chaqiruvchi ajratadi).
    Asosiy provayder xato bersa va AI_FALLBACK berilgan bo'lsa, keyingi provayderga o'tadi."""
    chain = config.ai_chain()
    ck = None
    if any(b.get("type") == "image" for b in blocks):           # faqat rasm so'rovlari keshlanadi
        ck = hashlib.sha256(json.dumps([chain, [model_name(p) for p in chain], system, blocks], sort_keys=True).encode()).hexdigest()
        hit = _CACHE.get(ck)
        if hit and time.monotonic() - hit[0] < _CACHE_TTL:
            return hit[1]

    failures: list[tuple[str, AIError]] = []
    text = None
    for prov in chain:
        try:
            text = await _ask_one(prov, system, blocks, max_tokens)
            break
        except AIError as e:
            failures.append((prov, e))
            if len(chain) > 1:
                logger.warning("AI provayder '%s' ishlamadi (%s), keyingisiga o'tiladi", prov, e)
    if text is None:
        first = failures[0][1]
        if len(failures) == 1:
            raise first
        rest = "; ".join(f"{label(p)}: {e}" for p, e in failures[1:])
        raise AIError(f"{first} (Zaxira provayderlar ham ishlamadi — {rest})") from first
    if len(failures) and logger.isEnabledFor(logging.INFO):
        logger.info("AI javobi zaxira provayderdan olindi (%s)", chain[len(failures)])
    if ck:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[ck] = (time.monotonic(), text)
    return text


_PNG_1PX = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


async def ping(prov: str | None = None) -> str:
    """Ulanish va rasm qabul qilishini tekshiradi (/ai_test). prov berilsa — faqat o'sha provayder (zaxirasiz).
    Muvaffaqiyatli bo'lsa tavsif qaytaradi."""
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _PNG_1PX}},
              {"type": "text", "text": 'Rasmdagi rangni bitta so\'z bilan ayt. JSON qaytar: {"color": "..."}'}]
    system = "Sen test yordamchisan. Faqat JSON qaytar."
    prov = prov or provider()
    text = await _ask_one(prov, system, blocks, 200)
    if not text.strip():
        raise AIError("AI bo'sh javob qaytardi.")
    return f"{label(prov)} ({model_name(prov)}) ishlayapti, rasm qabul qiladi."


# ---------------------------------------------------------------- ovoz -> matn
_TRANSCRIBE_PROMPT = ("Bu ovozli xabarni so'zma-so'z matnga yoz (o'zbek, rus yoki aralash tilda bo'lishi mumkin). "
                      "Faqat aytilgan gaplarni yoz, izoh qo'shma. Raqamlarni raqam bilan yoz.")


def voice_backend() -> str | None:
    """Ovozni matnga aylantirish uchun qaysi xizmat ishlatiladi: whisper / gemini / openai yoki None (kalit yo'q)."""
    if config.VOICE_API_KEY:
        return "whisper"
    if config.GEMINI_API_KEY:
        return "gemini"
    if config.OPENAI_API_KEY and (urlparse(config.OPENAI_BASE_URL).hostname or "") == "api.openai.com":
        return "openai"
    return None


async def _whisper(url: str, key: str, model: str, data: bytes, mime: str) -> str:
    form = aiohttp.FormData()
    form.add_field("model", model)
    form.add_field("response_format", "json")
    form.add_field("file", data, filename="voice.ogg", content_type=mime or "audio/ogg")
    async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
        async with session.post(url, headers={"Authorization": f"Bearer {key}"}, data=form) as resp:
            status, raw = resp.status, await resp.text()
    if status >= 400:
        logger.error("Ovoz -> matn xato %s: %s", status, raw[:300])
        host = urlparse(url).hostname or url
        if status in (401, 403):
            raise AIError(f"Ovoz ({host}): kalit noto'g'ri yoki ruxsat yo'q (HTTP {status}). .env dagi kalitni tekshiring.")
        d = _detail(raw)
        raise AIError(f"Ovoz ({host}, {model}): HTTP {status}" + (f": {d}" if d else ""))
    try:
        return str(json.loads(raw).get("text") or "").strip()
    except ValueError as e:
        raise AIError("Ovozli xabar javobini o'qib bo'lmadi.") from e


async def transcribe(data: bytes, mime: str = "audio/ogg") -> str:
    """Ovozli xabarni matnga aylantiradi. Kalit bo'lmasa yoki xato bo'lsa AIError."""
    backend = voice_backend()
    if backend is None:
        raise AIError("Ovozli xabarni o'qish uchun kalit yo'q: GEMINI_API_KEY (Google AI Studio) yoki "
                      "VOICE_API_KEY (Groq / OpenAI Whisper) kerak.")
    if backend == "whisper":
        return await _whisper(config.VOICE_BASE_URL.rstrip("/") + "/audio/transcriptions", config.VOICE_API_KEY,
                              config.VOICE_MODEL, data, mime)
    if backend == "openai":
        return await _whisper(config.OPENAI_BASE_URL.rstrip("/") + "/audio/transcriptions", config.OPENAI_API_KEY,
                              "whisper-1", data, mime)
    import base64
    headers = {"x-goog-api-key": config.GEMINI_API_KEY, "content-type": "application/json"}
    body = {"contents": [{"role": "user", "parts": [
        {"inline_data": {"mime_type": mime or "audio/ogg", "data": base64.b64encode(data).decode()}},
        {"text": _TRANSCRIBE_PROMPT}]}], "generationConfig": {"temperature": 0}}
    status, raw, _ = await _post(GEMINI_URL.format(model=config.GEMINI_MODEL), headers, body)
    if status >= 400:
        logger.error("Gemini ovoz xato %s: %s", status, raw[:300])
        raise AIError("Ovoz (Gemini): " + _user_message(status, raw, "gemini"))
    try:
        return _text_gemini(json.loads(raw)).strip()
    except ValueError as e:
        raise AIError("Ovozli xabar javobini o'qib bo'lmadi.") from e


async def voice_ping() -> str:
    """Ovoz xizmati kaliti va modeli ishlashini tekshiradi (/oqish). Muvaffaqiyatli bo'lsa tavsif, aks holda AIError."""
    backend = voice_backend()
    if backend is None:
        raise AIError("kalit yo'q (GEMINI_API_KEY yoki VOICE_API_KEY kerak)")
    if backend == "gemini":
        headers = {"x-goog-api-key": config.GEMINI_API_KEY, "content-type": "application/json"}
        body = {"contents": [{"role": "user", "parts": [{"text": "ping"}]}], "generationConfig": {"maxOutputTokens": 5}}
        status, raw, _ = await _post(GEMINI_URL.format(model=config.GEMINI_MODEL), headers, body)
        if status >= 400:
            raise AIError(_user_message(status, raw, "gemini"))
        return f"Gemini ({config.GEMINI_MODEL}) ishlayapti"
    base, key, model = ((config.VOICE_BASE_URL, config.VOICE_API_KEY, config.VOICE_MODEL) if backend == "whisper"
                        else (config.OPENAI_BASE_URL, config.OPENAI_API_KEY, "whisper-1"))
    async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
        async with session.get(base.rstrip("/") + "/models", headers={"Authorization": f"Bearer {key}"}) as resp:
            status, raw = resp.status, await resp.text()
    host = urlparse(base).hostname or base
    if status in (401, 403):
        raise AIError(f"{host}: kalit noto'g'ri yoki ruxsat yo'q (HTTP {status})")
    if status >= 400:
        raise AIError(f"{host}: HTTP {status}" + (f": {_detail(raw)}" if _detail(raw) else ""))
    return f"Whisper ({host}, {model}) ishlayapti"
