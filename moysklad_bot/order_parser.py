"""
order_parser.py — AI (Claude / Gemini / OpenAI-mos, ai.py) orqali buyurtmani tahlil qiladi.

Kiruvchi buyurtma 3 xil bo'lishi mumkin:
  - oddiy matn
  - rasm / skrinshot (base64)
  - forward qilingan xabar (matni yoki rasmi olinib, yuqoridagilarga keltiriladi)

Natija — strukturalangan dict:
{
  "direction": "demand" | "supply",
  "counterparty": "...",
  "items": [{"name": "...", "quantity": 10, "unit": "dona"}],
  "comment": "..."
}
"""
import json
import logging

import aiohttp  # noqa: F401  (testlar op.aiohttp.ClientSession'ni almashtiradi)

import ai


logger = logging.getLogger(__name__)

_TIMEOUT = aiohttp.ClientTimeout(total=60)

SYSTEM_PROMPT = (
    "Sen buyurtmalarni tahlil qiluvchi yordamchisan. Senga matn yoki rasm "
    "(skrinshot) ko'rinishida buyurtma beriladi. Vazifang — kim, qaysi mahsulotni "
    "va qancha buyurtma qilganini aniqlash.\n\n"
    "FAQAT quyidagi JSON formatida javob ber, boshqa hech narsa yozma "
    "(izoh, markdown belgilari ham yo'q):\n"
    "{\n"
    '  "direction": "demand yoki supply",\n'
    '  "counterparty": "mijoz yoki yetkazib beruvchi nomi yoki bo\'sh satr",\n'
    '  "items": [{"name": "mahsulot nomi", "quantity": son, "unit": "dona/kg/..."}],\n'
    '  "comment": "qo\'shimcha izoh yoki bo\'sh satr"\n'
    "}\n\n"
    "Qoidalar:\n"
    "- direction: mijozga sotish/jo'natish bo'lsa 'demand', omborga qabul "
    "qilish/postavshikdan kelsa 'supply'. Aniq bo'lmasa 'demand' deb ol.\n"
    "- quantity har doim son bo'lsin (masalan 10).\n"
    "- mahsulot topilmasa items bo'sh ro'yxat bo'lsin."
)


def _extract_json(text: str) -> dict:
    """Model javobidan JSON qismni ajratib oladi (atrofida ortiqcha matn/```json bo'lsa ham)."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lstrip().lower().startswith("json"):
            text = text.lstrip()[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1:
        text = text[start:end + 1]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("JSON obyekt kutilgan edi")
    return data


def _normalize(data: dict) -> dict:
    """Model javobini kutilgan shaklga keltiradi (noto'g'ri turlardan himoya)."""
    direction = data.get("direction")
    items = data.get("items")
    return {
        "direction": direction if direction in ("supply", "demand") else "demand",
        "counterparty": str(data.get("counterparty") or "").strip(),
        "items": [i for i in items if isinstance(i, dict)] if isinstance(items, list) else [],
        "comment": str(data.get("comment") or "").strip(),
    }


async def _call_claude(content: list) -> dict:
    """AI provayderiga (Claude yoki Gemini, ai.py) so'rov yuboradi va tahlil natijasini qaytaradi."""
    text = await ai.ask(SYSTEM_PROMPT, content)                       # AIError (RuntimeError) ko'tarishi mumkin
    try:
        return _normalize(_extract_json(text))
    except (ValueError, AttributeError) as e:
        logger.error("AI javobini o'qib bo'lmadi: %s | %s", e, text[:500])
        raise RuntimeError("Tahlil javobini o'qib bo'lmadi, buyurtmani qayta yuboring.") from e


async def parse_text_order(text: str) -> dict:
    """Matnli buyurtmani tahlil qiladi."""
    content = [{"type": "text", "text": f"Quyidagi buyurtmani tahlil qil:\n\n{text}"}]
    return await _call_claude(content)


async def parse_image_order(image_base64: str, media_type: str = "image/jpeg", caption: str = "") -> dict:
    """Rasm/skrinshot ko'rinishidagi buyurtmani tahlil qiladi (vision). caption — rasm bilan yozilgan izoh (bo'lsa)."""
    content = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": media_type,
                "data": image_base64,
            },
        },
        {"type": "text", "text": "Ushbu rasmdagi buyurtmani tahlil qil."},
    ]
    if caption and caption.strip():
        content[1]["text"] += f"\nRasm bilan birga yozilgan izoh (kontragent, miqdor yoki boshqa ma'lumot bo'lishi mumkin):\n{caption.strip()}"
    return await _call_claude(content)
