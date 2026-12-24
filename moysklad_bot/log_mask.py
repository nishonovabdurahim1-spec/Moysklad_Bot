"""
log_mask.py — loglarga maxfiy qiymatlar yozilmasin.

MoySklad webhook manzili «/ms-webhook?secret=...» ko'rinishida; veb-server (aiohttp) har so'rovni logga
yozganda shu satr ham chiqardi. install() barcha log yozuvlarida:
  - «secret=...», «token=...», «key=...», «api_key=...» qiymatlarini «***» qiladi,
  - .env dagi maxfiy qiymatlar (WEBHOOK_SECRET, bot tokeni, MoySklad tokeni, AI kalitlari, TG seanslari)
    matnda uchrasa ularni ham «***» qiladi.
"""
import logging
import re

import config

_QUERY = re.compile(r"(?i)\b(secret|token|api_key|apikey|key|sig|signature)=([^&\s\"'<>]+)")
_ENV_NAMES = ("WEBHOOK_SECRET", "TELEGRAM_BOT_TOKEN", "MOYSKLAD_TOKEN", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
              "OPENAI_API_KEY", "VOICE_API_KEY", "TG_API_HASH", "TG_SESSION", "TG_SESSION_2", "TG_SESSION_3")


def _secrets() -> list[str]:
    vals = []
    for name in _ENV_NAMES:
        v = str(getattr(config, name, "") or "").strip()
        if len(v) >= 8:
            vals.append(v)
    return sorted(set(vals), key=len, reverse=True)


def mask(text: str) -> str:
    if not text:
        return text
    for v in _secrets():
        if v in text:
            text = text.replace(v, "***")
    return _QUERY.sub(lambda m: f"{m.group(1)}=***", text)


class SecretFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        masked = mask(msg)
        if masked != msg:
            record.msg, record.args = masked, None
        if record.exc_text:
            record.exc_text = mask(record.exc_text)
        return True


def install() -> None:
    """Ildiz logger'ning barcha chiqish joylariga filtr qo'yadi (bir marta)."""
    root = logging.getLogger()
    for h in root.handlers:
        if not any(isinstance(f, SecretFilter) for f in h.filters):
            h.addFilter(SecretFilter())
