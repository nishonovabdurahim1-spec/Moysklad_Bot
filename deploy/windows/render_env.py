"""Render'dagi sozlamalarni .env ga qo'shadi (Windows o'rnatuvchisi ishlatadi).

Muhit: RENDER_API_KEY, RENDER_SERVICE_ID, ENV_FILE. Qiymatlar ekranga chiqmaydi.
.env da allaqachon qiymati bor kalitlar o'zgarmaydi; faqat yo'q yoki bo'shlari qo'shiladi.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

SKIP = {"PYTHON_VERSION", "PORT", "WEBAPP_URL", "DB_PATH", "WEB_HOST"}


def q(v: str) -> str:
    return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"


def fetch(key: str, sid: str) -> list[tuple[str, str]]:
    pairs, cursor = [], None
    while True:
        params = {"limit": "100"}
        if cursor:
            params["cursor"] = cursor
        req = urllib.request.Request(
            f"https://api.render.com/v1/services/{sid}/env-vars?" + urllib.parse.urlencode(params),
            headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        if not data:
            break
        for it in data:
            ev = it.get("envVar", it)
            k, v = ev.get("key"), ev.get("value") or ""
            if k and v and k not in SKIP and not k.startswith("RENDER"):
                pairs.append((k, v))
        cursor = data[-1].get("cursor")
        if len(data) < 100 or not cursor:
            break
    return pairs


def main() -> int:
    key = os.environ.get("RENDER_API_KEY", "").strip()
    sid, out = os.environ["RENDER_SERVICE_ID"], os.environ["ENV_FILE"]
    if not key:
        print("XATO: kalit bo'sh (joylanmadi).")
        return 3
    try:
        pairs = fetch(key, sid)
    except urllib.error.HTTPError as e:
        hint = {401: "kalit noto'g'ri yoki o'chirilgan.",
                403: "bu kalitga ruxsat yetmaydi.",
                404: "bu kalit Moysklad_Bot xizmati bor Render hisobiga tegishli emas."}.get(e.code, "")
        body = e.read(300).decode("utf-8", "replace").replace("\n", " ")
        print(f"XATO: Render {e.code} qaytardi: {hint}\n  Render javobi: {body}")
        return 3
    except Exception as e:  # tarmoq, SSL, antivirus va h.k.
        print(f"XATO: Render'ga ulanib bo'lmadi: {type(e).__name__}: {e}")
        return 3
    if not pairs:
        print("XATO: Render hech qanday sozlama qaytarmadi.")
        return 3

    have: dict[str, str] = {}
    lines: list[str] = []
    if os.path.exists(out):
        from dotenv import dotenv_values
        raw = open(out, "rb").read()
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig", errors="replace")
        lines = text.replace("\r\n", "\n").split("\n")
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines))
        have = {k: (v or "").strip() for k, v in dotenv_values(out).items()}
    add = [(k, v) for k, v in pairs if not have.get(k)]
    if lines:
        empty = {k for k, v in add if k in have}
        lines = [ln for ln in lines
                 if not (("=" in ln) and ln.split("=", 1)[0].replace("export ", "").strip() in empty)]
        while lines and not lines[-1].strip():
            lines.pop()
    else:
        lines = ["# Render'dan ko'chirilgan sozlamalar"]
    if add:
        if len(lines) > 1:
            lines.append("")
            lines.append("# Render'dan qo'shildi")
        lines += [f"{k}={q(v)}" for k, v in add]
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print(f"Render'dan {len(add)} ta sozlama qo'shildi ({len(pairs) - len(add)} tasi allaqachon bor edi).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
