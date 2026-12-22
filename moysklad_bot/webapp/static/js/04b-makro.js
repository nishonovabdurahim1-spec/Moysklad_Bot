/* 04b-makro.js — Makro: filial kodlari (M006 → «Макро - Глинка») va artikullar (1000121914 → MoySklad mahsuloti)ni o'rgatish.
   Bot Makro Excel faylini o'qiganda shu mosliklardan foydalanadi; o'rgatilmagani bo'lsa zakaz kutib turadi. API: webapp/makro_api.py */
"use strict";
async function mkLoad() {
  const M = S.mk;
  M.err = null;
  try { M.data = await api("/api/makro"); } catch (e) { M.err = e.message; M.data = M.data || null; }
  render();
}
async function mkPost(path, body, okMsg) {
  const M = S.mk;
  if (M.busy) return null;
  M.busy = true; render();
  try {
    const r = await api(path, {method: "POST", body});
    if (okMsg) toast(okMsg, true);
    M.busy = false; await mkLoad();
    return r;
  } catch (e) { M.busy = false; toast(e.message); render(); return null; }
}
const mkSaveProduct = (art, p, makroName) => { S.mk.edit = null; S.mk.q = ""; S.mk.found = []; return mkPost("/api/makro/product", {art, product_id: p.id, makro_name: makroName || ""}, "✅ " + art + " → " + p.name); };
const mkFind = debounce(async () => {
  const M = S.mk, q = M.q.trim();
  if (q.length < 2) { M.found = []; return render(); }
  try { M.found = await api("/api/products?q=" + encodeURIComponent(q)); } catch (e) { toast(e.message); M.found = []; }
  render();
});
const mkPct = s => Math.round(s * 100) + "%";

function mkSearchBox(onPick) {     // MoySklad mahsulotini qidirish va bitta bosishda tanlash
  const M = S.mk;
  return el("div", {style: "margin-top:8px"},
    el("input", {"data-k": "mkq", type: "search", placeholder: "🔍 MoySklad'dan mahsulot qidirish...", value: M.q, style: "width:100%;box-sizing:border-box",
      oninput: e => { M.q = e.target.value; mkFind(); }}),
    M.found.length ? el("div", {class: "list", style: "margin-top:6px"}, M.found.slice(0, 8).map(p =>
      el("div", {class: "row", style: "cursor:pointer", onclick: () => onPick(p)}, el("div", {class: "grow name"}, p.name), el("div", {class: "end"}, "✓")))) : null);
}

function mkOrdersCard(D) {
  const M = S.mk;
  if (!D.orders.length && !M.res) return null;
  return el("div", {class: "card", style: "padding:12px"},
    D.orders.length ? [
      el("div", {style: "font-weight:800"}, "⏳ Kutayotgan Makro zakazlari: " + D.orders.length + " ta"),
      el("div", {class: "hint", style: "margin:4px 0 6px"}, "Filial va mahsulotlarni o'rgatgach «Otgruzka qilish» ni bosing — fayl qayta yuborilmaydi."),
      D.orders.slice(0, 12).map(o => el("div", {class: "row"}, el("div", {class: "grow"}, el("div", {class: "name"}, o.store), el("div", {class: "sub"}, "№" + o.order_no + " · " + o.items + " ta mahsulot")))),
      el("button", {style: "margin:10px 0 0;width:100%", disabled: M.busy, onclick: async () => {
        if (!await confirmAsk("Kutayotgan " + D.orders.length + " ta Makro zakazi uchun MoySklad'da otgruzka yaratilsinmi?")) return;
        const r = await mkPost("/api/makro/retry", {}, null);
        if (r) { M.res = r.results; render(); }
      }}, M.busy ? "Ishlanmoqda..." : "▶️ Otgruzka qilish")] : null,
    M.res ? el("div", {style: "margin-top:8px"}, M.res.map(x => el("div", {class: "row"},
      el("div", {class: "grow"}, el("div", {class: "name"}, (x.status === "shipped" ? "✅ " : "⏳ ") + x.store), el("div", {class: "sub"}, x.text)),
      x.total ? el("div", {class: "end"}, fmt(x.total)) : null))) : null);
}

function mkProducts(D) {
  const M = S.mk, out = [];
  const good = D.pending.filter(p => p.best_id).length;
  if (D.pending.length) {
    out.push(el("div", {class: "card", style: "padding:12px"},
      el("div", {style: "font-weight:800"}, "✍️ O'rgatilmagan artikullar: " + D.pending.length + " ta"),
      el("div", {class: "hint", style: "margin-top:4px"}, "Bot o'xshashini taklif qiladi (⭐). To'g'ri mahsulotni bosing — eslab qolinadi."),
      good ? el("button", {style: "margin:10px 0 0;width:100%", disabled: M.busy, onclick: () => mkPost("/api/makro/accept", {}, "✅ Takliflar tasdiqlandi")},
        "⭐ Takliflarni tasdiqlash (" + good + " ta)") : null));
    D.pending.forEach(p => out.push(el("div", {class: "card", style: "padding:12px"},
      el("div", {class: "hint"}, "Makro " + p.art), el("div", {style: "font-weight:800"}, p.name),
      p.cands.length ? el("div", {class: "list", style: "margin-top:6px"}, p.cands.slice(0, 4).map(c =>
        el("div", {class: "row", style: "cursor:pointer" + (c.id === p.best_id ? ";background:color-mix(in srgb,var(--coral) 12%,transparent);border-radius:12px" : ""),
          onclick: () => mkSaveProduct(p.art, c, p.name)},
          el("div", {class: "grow name"}, (c.id === p.best_id ? "⭐ " : "") + c.name), el("div", {class: "end"}, mkPct(c.score))))) :
        el("div", {class: "err", style: "margin-top:6px"}, "O'xshashi topilmadi — qidiring"),
      M.edit === p.art ? mkSearchBox(x => mkSaveProduct(p.art, x, p.name)) :
        el("button", {class: "ghost", style: "margin:8px 0 0", onclick: () => { M.edit = p.art; M.q = ""; M.found = []; render(); }}, "🔍 Boshqa mahsulot"))));
  }
  const ed = M.edit && M.edit.startsWith("L:") ? M.edit.slice(2) : null;
  out.push(el("div", {class: "card", style: "padding:12px"},
    el("div", {style: "font-weight:800"}, "📦 O'rgatilgan artikullar: " + D.products.length + " ta"),
    D.products.some(p => p.auto) ? el("div", {class: "hint", style: "margin-top:4px"}, "🤖 belgilisini bot o'zi tanlagan — bir ko'rib chiqing.") : null,
    el("div", {class: "hint", style: "margin-top:4px"}, "«Nofaol» — bizda vaqtincha yo'q: Makro buyurtma qilsa otgruzkaga qo'shilmaydi, bot xabarda aytadi."),
    D.products.length ? null : el("div", {class: "hint", style: "margin-top:4px"}, "Hali yo'q. Makro faylini botga yuboring yoki pastdan qo'shing."),
    D.products.map(p => ed === p.art ? el("div", {style: "padding:8px 0"},
      el("div", {class: "hint"}, "Makro " + p.art + (p.makro_name ? " · " + p.makro_name : "")),
      el("div", {style: "font-weight:800"}, "→ " + p.product_name),
      mkSearchBox(x => mkSaveProduct(p.art, x, p.makro_name)),
      el("div", {style: "display:flex;gap:8px;margin-top:8px"},
        el("button", {class: "more", style: "margin:0;flex:1", onclick: () => { M.edit = null; render(); }}, "Bekor"),
        el("button", {class: "more", style: "margin:0;flex:1;color:var(--red,#c0392b)", onclick: async () => {
          if (await confirmAsk(p.art + " mosligi o'chirilsinmi?")) { M.edit = null; mkPost("/api/makro/product", {art: p.art, product_id: ""}, "O'chirildi"); }
        }}, "O'chirish"))) :
      el("div", {class: "row", style: "cursor:pointer" + (p.off ? ";opacity:.55" : ""), onclick: () => { M.edit = "L:" + p.art; M.q = ""; M.found = []; render(); }},
        el("div", {class: "grow"}, el("div", {class: "name"}, (p.off ? "⛔ " : "") + (p.missing ? "⚠️ " : "") + p.product_name),
          el("div", {class: "sub"}, p.art + (p.makro_name ? " · " + p.makro_name : "") + (p.missing ? " · MoySklad'da yo'q" : "")),
          p.auto ? el("div", {class: "sub", style: "color:#d9622b"}, "🤖 bot o'zi tanladi (" + mkPct(p.auto) + ") — to'g'ri bo'lmasa bosib o'zgartiring") : null),
        el("button", {class: "more", style: "margin:0 0 0 8px;padding:6px 10px;width:auto;font-size:13px;white-space:nowrap" + (p.off ? ";background:var(--coral);color:#fff" : ""),
          "aria-label": p.off ? "Faol qilish" : "Nofaol qilish", disabled: M.busy,
          onclick: e => { e.stopPropagation(); mkPost("/api/makro/active", {art: p.art, active: p.off}, p.off ? "✅ Faol: " + p.product_name : "⛔ Nofaol: " + p.product_name); }},
          p.off ? "Faol qilish" : "Nofaol")))));
  out.push(M.edit === "new" ? el("div", {class: "card", style: "padding:12px"},
    el("div", {style: "font-weight:800"}, "＋ Yangi artikul"),
    el("input", {"data-k": "mkart", inputmode: "numeric", placeholder: "Makro artikuli (masalan 1000121914)", value: M.newArt, style: "width:100%;box-sizing:border-box;margin-top:8px",
      oninput: e => { M.newArt = e.target.value.replace(/\D/g, ""); }}),
    el("input", {"data-k": "mkname", placeholder: "Makro nomi (ixtiyoriy)", value: M.newName, style: "width:100%;box-sizing:border-box;margin-top:8px",
      oninput: e => { M.newName = e.target.value; }}),
    mkSearchBox(x => { if (!M.newArt) return toast("Avval artikulni yozing"); const a = M.newArt, n = M.newName; M.newArt = ""; M.newName = ""; mkSaveProduct(a, x, n); }),
    el("button", {class: "more", style: "margin:8px 0 0;width:100%", onclick: () => { M.edit = null; render(); }}, "Bekor"))
    : el("button", {class: "more", style: "margin:0 0 10px;width:100%", onclick: () => { M.edit = "new"; M.q = ""; M.found = []; render(); }}, "＋ Artikul qo'shish"));
  return out;
}

function mkStores(D) {
  const M = S.mk, out = [];
  const agentSel = (val, onchange) => el("select", {style: "margin-top:8px;width:100%", onchange: e => onchange(e.target.value)},
    el("option", {value: ""}, "Makro kontragentini tanlang..."), D.agents.map(a => el("option", {value: a.id, selected: a.id === val}, a.name)));
  const delCode = async (c, a) => {
    if (await confirmAsk("«" + c + "» → " + a.name + " bog'lanishi o'chirilsinmi?")) mkPost("/api/makro/store", {code: c, agent_id: ""}, "O'chirildi");
  };
  const saveCode = (agentId) => {
    const t = M.newCode.trim();
    if (!t) return toast("Excel'dagi kod yoki nomni yozing");
    if (!agentId) return toast("Kontragentni tanlang");
    M.newCode = ""; M.newAgent = ""; M.edit = null;
    mkPost("/api/makro/store", {code: t, agent_id: agentId}, "✅ Saqlandi");
  };
  const codeInput = () => el("input", {"data-k": "mkcode", placeholder: "Excel'dagi kod yoki nom: M006 yoki M006-ТАШ..ГЛИНКА", value: M.newCode,
    style: "width:100%;box-sizing:border-box;margin-top:8px", oninput: e => { M.newCode = e.target.value; }});
  D.pending_stores.forEach(s => out.push(el("div", {class: "card", style: "padding:12px"},
    el("div", {style: "font-weight:800"}, "✍️ " + s.store),
    el("div", {class: "hint", style: "margin-top:4px"}, "Bu filial hali bog'lanmagan — qaysi kontragent?"),
    agentSel("", v => v && mkPost("/api/makro/store", {code: s.code || s.store, agent_id: v}, "✅ " + (s.code || s.store) + " bog'landi")))));
  const open = M.edit && M.edit.startsWith("A:") ? D.agents.find(a => a.id === M.edit.slice(2)) : null;
  if (open) {
    out.push(el("div", {class: "card", style: "padding:12px"},
      el("div", {style: "font-weight:800;font-size:17px"}, open.name),
      el("div", {class: "hint", style: "margin-top:4px"}, "Makro Excel faylidagi shu filialning kodi yoki nomi («Маркет-КодНазвание» ustuni). Bir nechta yozish mumkin."),
      open.codes.length ? el("div", {style: "display:flex;flex-wrap:wrap;gap:6px;margin-top:10px"}, open.codes.map(c =>
        el("button", {class: "more", style: "margin:0;padding:8px 12px;width:auto;font-size:14px", "aria-label": c + " ni o'chirish", onclick: () => delCode(c, open)}, c + "  ×"))) :
        el("div", {class: "hint", style: "margin-top:10px;color:#d9622b"}, "Hali yozilmagan — bot nomi bo'yicha o'zi topishga harakat qiladi."),
      codeInput(),
      el("div", {style: "display:flex;gap:8px;margin-top:10px"},
        el("button", {class: "more", style: "margin:0;flex:1", onclick: () => { M.edit = null; M.newCode = ""; render(); }}, "Orqaga"),
        el("button", {class: "more", style: "margin:0;flex:1.4;background:var(--coral);color:#fff", disabled: M.busy, onclick: () => saveCode(open.id)}, "Qo'shish ✓"))));
    return out;
  }
  out.push(el("div", {class: "hint", style: "margin:0 4px 8px"}, "Filialni bosing va Excel'dagi kodi yoki nomini qo'shing."));
  out.push(el("div", {class: "card", style: "padding:6px 12px"},
    D.agents.length ? D.agents.map(a => el("div", {class: "row", style: "cursor:pointer", role: "button",
      onclick: () => { M.edit = "A:" + a.id; M.newCode = ""; render(); window.scrollTo(0, 0); }},
      el("div", {class: "grow"}, el("div", {class: "name"}, a.name),
        el("div", {class: "sub", style: a.codes.length ? "" : "color:#d9622b"}, a.codes.length ? "Excel: " + a.codes.join(", ") : "✍️ kod yozilmagan (nomi bo'yicha o'zi topadi)")),
      el("div", {class: "end"}, "›"))) : el("div", {class: "empty"}, "MoySklad'da «Макро - …» kontragent topilmadi")));
  out.push(M.edit === "store" ? el("div", {class: "card", style: "padding:12px"},
    el("div", {style: "font-weight:800"}, "＋ Filial kodi"),
    codeInput(),
    agentSel(M.newAgent, v => { M.newAgent = v; }),
    el("div", {style: "display:flex;gap:8px;margin-top:10px"},
      el("button", {class: "more", style: "margin:0;flex:1", onclick: () => { M.edit = null; render(); }}, "Bekor"),
      el("button", {class: "more", style: "margin:0;flex:1.4;background:var(--coral);color:#fff", disabled: M.busy, onclick: () => saveCode(M.newAgent)}, "Saqlash ✓")))
    : el("button", {class: "more", style: "margin:0 0 10px;width:100%", onclick: () => { M.edit = "store"; render(); }}, "＋ Filial kodi qo'shish"));
  return out;
}

function makroView() {
  const M = S.mk, D = M.data;
  const head = [
    el("div", {style: "display:flex;align-items:center;gap:8px;margin:0 0 10px"},
      backBtn(() => { M.open = false; M.edit = null; render(); }, {style: "margin:0"}),
      el("div", {style: "font-weight:800;font-size:18px"}, "🛒 Makro"),
      el("div", {class: "hint", style: "margin-left:auto"}, "filial va mahsulotlar")),
    el("div", {class: "seg", style: "margin-bottom:10px"},
      el("button", {class: M.tab === "prod" ? "on" : "", onclick: () => { M.tab = "prod"; M.edit = null; render(); }}, "📦 Mahsulotlar" + (D && D.pending.length ? " · " + D.pending.length : "")),
      el("button", {class: M.tab === "store" ? "on" : "", onclick: () => { M.tab = "store"; M.edit = null; render(); }}, "🏪 Filiallar" + (D && D.pending_stores.length ? " · " + D.pending_stores.length : "")))];
  if (!D) {
    if (!M.err && !M.loading) { M.loading = true; mkLoad().finally(() => { M.loading = false; }); }
    return [...head, el("div", {class: "card"}, M.err ? el("div", {class: "err"}, "⚠️ " + M.err, el("button", {class: "more", onclick: () => { M.err = null; render(); }}, "Qayta urinish")) : spinner())];
  }
  return [...head, mkOrdersCard(D), ...(M.tab === "store" ? mkStores(D) : mkProducts(D)),
    el("div", {class: "hint", style: "text-align:center;margin:6px 0 18px"}, "Makro Excel faylini botga yuboring — o'rgatilganlari bo'yicha otgruzka o'zi yaratiladi."),
    el("div", {style: "height:96px"})].filter(Boolean);
}
