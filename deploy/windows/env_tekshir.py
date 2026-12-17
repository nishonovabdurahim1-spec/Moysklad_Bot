"""Windows: .env faylini tekshiradi va tuzatadi (qiymatlarni ekranga chiqarmaydi).

python env_tekshir.py PATH [--add-missing] [--clean]
  - har doim: BOM va UTF-16 (Bloknot "Unicode") ni olib tashlab, oddiy UTF-8 qilib qayta yozadi;
  - --add-missing: yetishmayotgan majburiy kalitlar uchun KALIT='' qatorlarini qo'shadi;
  - --clean: qiymati bo'sh qatorlarni o'chiradi (bo'sh son bot ishga tushishini buzadi).
Chiqish kodi: 0 = hammasi joyida, 2 = majburiy sozlama yetishmaydi (nomlari chiqariladi).
"""
import sys

from dotenv import dotenv_values

NOTE = "# Shu qatorlarni to'ldiring: qiymatni '' ichiga joylang"
PROVIDERS = (("anthropic", "ANTHROPIC_API_KEY"), ("gemini", "GEMINI_API_KEY"), ("openai", "OPENAI_API_KEY"))


def read_text(path: str) -> str:
    try:
        raw = open(path, "rb").read()
    except FileNotFoundError:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def line_key(line: str) -> str:
    s = line.strip()
    if not s or s.startswith("#") or "=" not in s:
        return ""
    k = s.split("=", 1)[0].strip()
    return k[7:].strip() if k.startswith("export ") else k


def missing_keys(vals: dict) -> list[str]:
    v = {k: (x or "").strip() for k, x in vals.items()}
    prov = v.get("AI_PROVIDER", "").lower()
    names = dict(PROVIDERS)
    if prov not in names:
        prov = next((p for p, k in PROVIDERS if v.get(k)), "anthropic")
    need = ["TELEGRAM_BOT_TOKEN", "MOYSKLAD_TOKEN", "ADMIN_IDS", names[prov]]
    return [k for k in need if not v.get(k)]


def main() -> int:
    if len(sys.argv) < 2:
        print("foydalanish: env_tekshir.py PATH [--add-missing] [--clean]")
        return 1
    path, flags = sys.argv[1], set(sys.argv[2:])
    text = read_text(path)
    lines = text.split("\n")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    vals = dotenv_values(path)
    miss = missing_keys(vals)

    if "--clean" in flags:
        empty = {k for k, x in vals.items() if not (x or "").strip()}
        lines = [ln for ln in lines if line_key(ln) not in empty and not ln.startswith(NOTE)]
    if "--add-missing" in flags and miss:
        present = {line_key(ln) for ln in lines}
        add = [f"{k}=''" for k in miss if k not in present]
        if add:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", NOTE] + add
    out = "\n".join(lines).rstrip("\n") + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(out)

    if miss:
        print("Yetishmayapti: " + ", ".join(miss))
        return 2
    print(f"Sozlamalar joyida ({sum(1 for x in vals.values() if (x or '').strip())} ta).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
