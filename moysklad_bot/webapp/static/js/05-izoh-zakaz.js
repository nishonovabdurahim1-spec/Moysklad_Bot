/* 05-izoh-zakaz.js — Izoh tekshiruvi va lug'at; Zakaz bo'limi, zakaz tafsiloti, nakladnoy, tahrirlash.
   Mini App bir nechta oddiy <script> fayliga bo'lingan: hammasi index.html dagi tartibda yuklanadi va umumiy o'zgaruvchilarni (S, tg, el, render...) bo'lishadi. */
"use strict";
/* ---------- Izoh tekshiruvi + lug'at: tochka yozuvini bir marta o'rgatasiz, bot keyin o'zi biladi ---------- */
async function cmCheck() {
  const C = S.cm; if (!C.text.trim() || C.busy) return;
  C.busy = true; C.items = null; render();
  try { C.items = (await api("/api/comment-check", {method: "POST", body: {text: C.text}})).items; } catch (e) { toast(e.message); }
  C.busy = false; render();
}
async function cmLoadList() {
  try { S.cm.list = (await api("/api/comment-aliases")).items; } catch (e) { toast(e.message); S.cm.list = S.cm.list || []; }
  render();
}
const cmFind = debounce(async () => {
  const q = S.cm.q.trim(); if (q.length < 2) { S.cm.found = []; return render(); }
  try { S.cm.found = await api("/api/products?q=" + encodeURIComponent(q)); } catch (_) { S.cm.found = []; }
  render();
}, 300);
function cmTeach(i) {
  const old = i.learned && S.cm.list ? S.cm.list.find(a => a.phrase === i.alias) : null;
  S.cm.teach = {raw: i.raw, phrase: i.alias || i.name, per: old ? old.per : (i.per || 1), picks: old ? old.product.split(";") : (i.learned ? (i.matches || []).map(m => m.name) : []), busy: false};
  S.cm.q = ""; S.cm.found = []; render();
}
async function cmSave() {
  const T = S.cm.teach; if (!T || T.busy) return;
  if (!T.phrase.trim()) return toast("Tochka yozgan so'zni kiriting");
  if (!T.picks.length) return toast("Bot qo'shadigan mahsulotni tanlang");
  T.busy = true; render();
  try {
    await api("/api/comment-aliases", {method: "POST", body: {phrase: T.phrase, product: T.picks.join(";"), per: T.per}});
    toast("Eslab qoldim ✓", true);
    S.cm.teach = null; S.cm.q = ""; S.cm.found = []; S.cm.list = null;
    if (S.cm.showList) cmLoadList();
    await cmCheck();
  } catch (e) { T.busy = false; toast(e.message); render(); }
}
async function cmDelete(a) {
  if (!(await confirmAsk(`«${a.phrase}» ni lug'atdan o'chirasizmi?`))) return;
  try {
    await api("/api/comment-aliases?alias=" + encodeURIComponent(a.phrase), {method: "DELETE"});
    S.cm.list = null; await cmLoadList(); if (S.cm.items) { S.cm.busy = false; await cmCheck(); }
  } catch (e) { toast(e.message); }
}
const qtyText = x => String(+Number(x).toFixed(3));
function cmTeachPanel(T) {
  return el("div", {style: "margin-top:10px;padding-top:10px;border-top:1.5px dashed var(--line)"},
    el("div", {style: "font-weight:800"}, "🎓 Botga o'rgatish"),
    el("div", {class: "hint", style: "margin:4px 0 8px"}, "Tochka shunday yozsa, bot pastdagi mahsulotni o'zi qo'shadi."),
    el("div", {class: "hint"}, "Tochka yozgan so'z"),
    el("input", {"data-k": "cmphrase", value: T.phrase, style: "width:100%;box-sizing:border-box", oninput: ev => { T.phrase = ev.target.value; }}),
    el("div", {class: "hint", style: "margin-top:10px"}, "Bot nimani qo'shsin? (MoySklad mahsuloti)"),
    T.picks.length ? el("div", {style: "display:flex;flex-wrap:wrap;gap:6px;margin:6px 0"}, T.picks.map((n, k) =>
      el("button", {class: "more", style: "margin:0;padding:6px 12px;font-size:13px", onclick: () => { T.picks.splice(k, 1); render(); }}, n + " ✕"))) : null,
    el("input", {"data-k": "cmq", placeholder: "＋ Mahsulot nomini yozib qidiring...", value: S.cm.q, style: "width:100%;box-sizing:border-box",
      oninput: ev => { S.cm.q = ev.target.value; cmFind(); }}),
    S.cm.found.length ? el("div", {style: "margin-top:8px"}, S.cm.found.slice(0, 8).map(p =>
      el("div", {class: "row", style: "cursor:pointer", onclick: () => { if (!T.picks.includes(p.name)) T.picks.push(p.name); S.cm.found = []; S.cm.q = ""; render(); }},
        el("div", {class: "grow"}, el("div", {class: "name"}, p.name)), el("div", {class: "end"}, "＋")))) : null,
    el("div", {class: "hint", style: "margin-top:10px"}, "1 blok/quti = nechta dona? (faqat izohda «блок / quti / коробка» yozilganda hisobga olinadi)"),
    el("input", {"data-k": "cmper", inputmode: "decimal", value: T.per, style: "width:100%;box-sizing:border-box", oninput: ev => { T.per = ev.target.value; }}),
    el("div", {style: "display:flex;gap:8px;margin-top:14px"},
      el("button", {class: "more", style: "margin:0;flex:1", onclick: () => { S.cm.teach = null; render(); }}, "Bekor"),
      el("button", {class: "more", id: "cmsave", style: "margin:0;flex:1.4;background:var(--coral);color:#fff", disabled: T.busy, onclick: cmSave}, T.busy ? "Saqlanmoqda..." : "Eslab qol ✓")));
}
function cmListCard() {
  const C = S.cm;
  return el("div", {class: "card"},
    el("button", {class: "more", id: "cmlist", style: "margin:0;width:100%", onclick: () => { C.showList = !C.showList; if (C.showList && C.list === null) cmLoadList(); else render(); }},
      (C.showList ? "▾ " : "▸ ") + "📚 O'rgatilgan so'zlar" + (C.list ? ` (${C.list.length})` : "")),
    C.showList ? (C.list === null ? spinner() : C.list.length ?
      el("div", {style: "margin-top:8px"}, C.list.map(a => el("div", {class: "row"},
        el("div", {class: "grow"}, el("div", {class: "name"}, a.phrase),
          el("div", {class: "hint"}, "→ " + a.product.split(";").join(" + ") + (a.per !== 1 ? ` · 1 blok = ${qtyText(a.per)} dona` : ""))),
        el("button", {class: "more", "aria-label": a.phrase + " ni o'chirish", style: "margin:0;padding:6px 12px", onclick: () => cmDelete(a)}, "🗑")))) :
      el("div", {class: "hint", style: "margin-top:8px"}, "Hali hech narsa o'rgatilmagan. Pastdagi tekshiruvda noma'lum qatorni «🎓 O'rgatish» bilan qo'shing.")) : null);
}
function cmView() {
  const C = S.cm, I = C.items;
  const ico = {ok: "✅", maybe: "❓", none: "❌", noqty: "⚠️", bad: "⚠️"};
  const cnt = k => I ? I.filter(i => i.status === k).length : 0;
  return [
    el("div", {class: "card"},
      el("div", {style: "font-weight:800"}, "💬 Izoh tekshiruvi"),
      el("div", {class: "hint", style: "margin:4px 0 8px"}, "Tochka izohini shu yerga qo'ying — bot har qatorni tekshiradi. Tushunmagan qatorni «🎓 O'rgatish» bilan bir marta o'rgating: keyingi zakazlarda bot o'zi qo'shadi. Hech narsa yaratilmaydi."),
      el("textarea", {rows: 7, "data-k": "cmtext", placeholder: "Кола 0.5 24шт\nГарила 1 блок\nБодринг 1 кг", style: "width:100%;box-sizing:border-box", oninput: e => { C.text = e.target.value; }}, C.text),
      el("button", {class: "more", id: "cmcheck", style: "margin:8px 0 0;width:100%;background:var(--coral);color:#fff", disabled: C.busy, onclick: cmCheck}, C.busy ? "Tekshirilmoqda..." : "Tekshirish")),
    I ? el("div", {class: "card", style: "background:var(--navy);color:var(--on-navy)"},
      el("b", {}, `✅ ${cnt("ok")} topildi · ❓ ${cnt("maybe")} aniq emas · ❌ ${cnt("none") + cnt("noqty") + cnt("bad")} topilmadi`)) : null,
    I ? I.map(i => el("div", {class: "card cmitem", style: "padding:12px"},
      el("div", {style: "display:flex;justify-content:space-between;gap:8px"},
        el("div", {style: "font-weight:800"}, (ico[i.status] || "") + " " + i.raw),
        el("div", {class: "hint"}, i.qty ? `${qtyText(i.qty)} ${i.unit}` : "")),
      i.status === "noqty" ? el("div", {class: "err", style: "margin-top:6px"}, "Miqdor topilmadi") : null,
      i.status === "none" ? el("div", {class: "err", style: "margin-top:6px"}, "MoySklad'da mos mahsulot topilmadi") : null,
      i.status === "bad" ? el("div", {class: "err", style: "margin-top:6px"}, i.error) : null,
      i.learned && i.status === "ok" ?
        el("div", {class: "hint", style: "margin-top:6px;font-weight:700"}, "📚 Lug'atdan: " + i.matches.map(m => m.name).join(" + ") + (i.final_qty && i.final_qty !== i.qty ? ` · ${qtyText(i.final_qty)} dona` : "")) :
        i.matches.map((m, k) => el("div", {class: "hint", style: "margin-top:6px;" + (k === 0 ? "font-weight:700" : "")},
          (k === 0 ? "→ " : "   ") + m.name + (m.uom ? " · " + m.uom : ""))),
      i.stock !== null && i.stock !== undefined
        ? el("div", {class: i.minus ? "err" : "hint", style: "margin-top:4px"}, i.minus ? `⚠️ Skladda ${i.stock} bor — minusga ketadi` : `📦 Skladda ${i.stock} bor`) : null,
      C.teach && C.teach.raw === i.raw ? cmTeachPanel(C.teach) :
        el("button", {class: "more cmteach", style: "margin:10px 0 0;padding:7px 14px;font-size:13px", onclick: () => cmTeach(i)}, i.learned ? "✏️ O'zgartirish" : "🎓 O'rgatish"))) : null,
    cmListCard()];
}

function ordView() {
  const W = S.role === "worker";
  if (W && !["dem", "ab"].includes(S.zv)) S.zv = "dem";      // ishchi: faqat Otgruzka va Abarot (ko'rish)
  const nNew = S.ship.sum ? (S.ship.sum.new || 0) : 0;
  const newBtn = W ? null : el("button", {class: "newbtn", onclick: () => newOrder()}, "＋ Yangi zakaz yozish");
  const top = el("div", {class: "card"}, el("div", {class: "seg two", style: "display:grid;grid-template-columns:1fr 1fr;gap:8px;overflow:visible"},
    (W ? [["dem", "📤 Otgruzka"], ["ab", "🔄 Abarot"]] : [["ship", "🆕 Zakaz" + (nNew ? " · " + nNew : "")], ["dem", "📤 Otgruzka"], ["all", "🧾 Hammasi"], ["ab", "🔄 Abarot"]]).map(([k, label]) =>
      el("button", {class: S.zv === k ? "on" : "", onclick: () => { S.zv = k; render(); }}, label))),
    W ? null : el("button", {class: "more", style: "margin:8px 0 0;width:100%" + (S.zv === "std" ? ";background:var(--coral);color:#fff" : ""), onclick: () => { S.zv = "std"; S.std.sel = null; render(); }}, "📏 Standartlar"),
    W ? null : el("button", {class: "more", style: "margin:8px 0 0;width:100%" + (S.zv === "cm" ? ";background:var(--coral);color:#fff" : ""), onclick: () => { S.zv = "cm"; render(); }}, "💬 Izoh tekshiruvi"),
    // Viloyat nakladnoylari: Hujjat bo'limidan shu yerga ko'chirildi (u yerda endi Makro)
    W ? null : el("button", {class: "more", style: "margin:8px 0 0;width:100%" + (S.zv === "vl" ? ";background:var(--coral);color:#fff" : ""),
      onclick: () => { S.zv = "vl"; S.vl.open = true; applyOrgRule(); if (S.vl.list === null) vlLoad(); render(); window.scrollTo(0, 0); }}, "🚚 Viloyat nakladnoylari"));
  if (S.zv === "vl" && !S.vl.open) S.zv = "ship";                  // Viloyat'dan «Orqaga» — yangi zakazlarga
  if (S.zv === "vl") return [top, ...[].concat(vilView())];
  if (S.zv === "std") return [top, ...[].concat(stdView())];
  if (S.zv === "cm") return [top, ...[].concat(cmView())];
  if (S.zv === "ship") {
    const H = S.ship;
    if (H.rows === null && !H.loading) { H.loading = true; setTimeout(loadShip, 0); }
    const stat = (v, t) => el("div", {class: "stat"}, el("b", {}, v), el("span", {}, t));
    const loaded = H.rows !== null;
    const retry = () => { resetShip(); render(); };
    const sections = [];
    if (!loaded) sections.push(el("div", {class: "card"}, spinner()));
    else if (H.err) sections.push(el("div", {class: "card"}, el("div", {class: "err"}, "⚠️ " + H.err,
      el("button", {class: "more", onclick: retry}, "Qayta urinish"))));
    else {
      // 1) Yangi tushgan zakazlar («Новый») — asosiy ro'yxat
      sections.push(el("div", {class: "card"}, H.fresh.length
        ? [el("h3", {}, "🆕 Yangi zakazlar"), el("div", {class: "list"}, H.fresh.map(o => orderRow(o, false)))]
        : el("div", {class: "empty"}, "Hozircha yangi zakaz yo'q ✅")));
      // 2) «Собран» bo'lib otgruzka kutayotganlar — faqat bo'lsa ko'rsatiladi
      if (H.rows.length) sections.push(el("div", {class: "card"},
        el("h3", {}, "📦 Otgruzka kutayotganlar («Собран»)"), el("div", {class: "list"}, H.rows.map(o => orderRow(o, false)))));
    }
    return [newBtn, top,
      H.sum ? el("div", {class: "stats"}, stat(H.sum.new || 0, "yangi"),
        stat(H.sum.pending, "kutilmoqda"), stat(H.sum.today_count, "bugun otgruzka")) : null,
      ...sections];
  }
  if (S.zv === "ab") return [newBtn, top, ...abarotView()].filter(Boolean);
  if (S.zv === "dem") {
    const D = S.dem;
    if (D.rows === null && !D.loading) { D.loading = true; setTimeout(loadDemands, 0); }
    return [newBtn, top,
      el("div", {class: "card"},
        el("input", {"data-k": "dq", type: "search", placeholder: "👤 Kontragent yoki otgruzka raqami...", value: D.q,
          oninput: e => { D.q = e.target.value; demSearch(); }}),
        el("div", {class: "sum", style: "display:flex;gap:6px;flex-wrap:wrap;margin-top:10px"},
          [["", "", "Hammasi"], [0, 0, "Bugun"], [6, 0, "7 kun"], [29, 0, "30 kun"]].map(([a, b, t]) =>
            el("button", {class: "more", style: "margin:0;padding:8px 12px;width:auto" + (isPeriod(D, a, b) ? ";background:var(--navy);color:var(--on-navy)" : ""),
              onclick: () => { setPeriod(D, a, b); }}, t))),
        el("div", {style: "display:flex;gap:8px;align-items:center;margin-top:10px"},
          el("input", {"data-k": "dfrom", type: "date", value: D.from, style: "flex:1", oninput: e => { D.from = e.target.value; demSearch(); }}),
          el("span", {}, "—"),
          el("input", {"data-k": "dto", type: "date", value: D.to, style: "flex:1", oninput: e => { D.to = e.target.value; demSearch(); }}))),
      demSummary(D),
      el("div", {class: "card"}, listBody(D, null, "Otgruzka topilmadi", () => { resetDem(); render(); }, demandGroups))];
  }
  const H = S.ord;
  if (H.rows === null && !H.loading) { H.loading = true; setTimeout(loadOrders, 0); }
  return [newBtn, top,
    el("div", {class: "card"},
      el("input", {"data-k": "oq", type: "search", placeholder: "Buyurtma raqami yoki kontragent...", value: H.q,
        oninput: e => { H.q = e.target.value; ordSearch(); }}),
      el("div", {class: "seg", style: "margin-top:8px"}, ["all", ...H.states].map(st =>
        el("button", {class: H.state === st ? "on" : "", onclick: () => { H.state = st; resetOrd(); render(); }},
          st === "all" ? "Hammasi" : st)))),
    el("div", {class: "card"}, listBody(H, o => orderRow(o, true), "Buyurtma topilmadi", () => { resetOrd(); render(); }))];
}

/* --- buyurtma tafsiloti --- */
async function openOrder(id) {
  S.tab = "ord"; S.cd = null;
  S.od = {id, det: null, err: null, loading: true, editing: false, cmt: "", busy: false};
  render(); window.scrollTo(0, 0);
  try { S.od.det = await api("/api/orders/" + encodeURIComponent(id)); initShipOpts(S.od); }
  catch (e) { S.od.err = e.message; }
  S.od.loading = false; render();
}

function closeOrder() {
  const back = S.od && S.od.back;
  S.od = null; resetShip(); resetOrd(); resetDem(); S.ab.stale = true;
  if (back) S.tab = back;
  render();
}

// Tarixdagi kirim/chiqim hujjatini ochish (o'zgartirish + nakladnoy). Zakazga bog'langan otgruzka — zakaz orqali ochiladi.
async function openDoc(type, id) {
  S.tab = "ord"; S.cd = null;
  S.od = {id, kind: type, back: S.role === "worker" ? "ord" : "hist", det: null, err: null, loading: true, editing: false, cmt: "", busy: false};
  render(); window.scrollTo(0, 0);
  try {
    const det = await api(`/api/docs/${type}/${encodeURIComponent(id)}`);
    if (det.order_id) { S.od = null; return openOrder(det.order_id); }
    S.od.det = det;
  } catch (e) { S.od.err = e.message; }
  S.od.loading = false; render();
}

async function saveComment() {
  const D = S.od;
  try {
    const r = await api(`/api/orders/${encodeURIComponent(D.id)}/comment`, {method: "POST", body: {text: D.cmt}});
    D.det.comment = r.comment; D.editing = false; toast("Izoh saqlandi", true);
  } catch (e) { toast(e.message); }
  render();
}

function commentCard(o, D) {
  if (D.editing) {
    return el("div", {class: "card"}, el("h3", {}, "📝 Izoh"),
      el("textarea", {"data-k": "odcmt", value: D.cmt, oninput: e => { D.cmt = e.target.value; }}),
      el("div", {style: "display:flex;gap:8px"},
        el("button", {class: "more", style: "flex:1;margin:12px 0 0", onclick: () => { D.editing = false; render(); }}, "Bekor"),
        el("button", {class: "more", style: "flex:1;margin:12px 0 0", onclick: saveComment}, "Saqlash")));
  }
  if (!o.comment && o.has_demand) return null;
  return el("div", {class: "card"}, el("h3", {}, "📝 Izoh"),
    o.comment ? [el("div", {class: "note"}, o.comment),
      el("div", {class: "hint", style: "margin-top:8px"}, "⚠️ Izohda qo'shimcha zakaz bo'lishi mumkin — tekshiring.")]
      : el("div", {class: "hint"}, "Izoh yo'q"),
    o.has_demand ? null : el("button", {class: "more", onclick: () => { D.editing = true; D.cmt = o.comment; render(); }},
      "✏️ Izohni o'zgartirish"));
}

function odView() {
  const D = S.od;
  const back = backBtn(closeOrder, {class: "ghost bk back"});
  if (D.loading) return [back, spinner()];
  if (D.err) return [back, el("div", {class: "err"}, "⚠️ " + D.err)];
  const o = D.det, kv = (k, v) => el("div", {class: "kv"}, el("span", {class: "hint"}, k), el("b", {}, v));
  if (S.role === "worker") return [back,         // ishchi: faqat ko'radi — o'zgartirish, nakladnoy, otgruzka boshqaruvi yo'q
    el("div", {class: "card"}, el("h3", {}, (D.kind ? (D.kind === "supply" ? "📥 Kirim № " : "📤 Chiqim № ") : "🧾 Buyurtma № ") + o.name),
      kv("Holat", o.state), kv("Sana", fmtMoment(o.moment)), kv("Kontragent", o.agent), kv("Tashkilot", o.org), kv("Ombor", o.store),
      o.comment ? el("div", {class: "note", style: "margin-top:8px"}, "💬 " + o.comment) : null),
    el("div", {class: "card"}, el("h3", {}, "🛒 Mahsulotlar"),
      o.items.map(it => el("div", {class: "item"},
        el("div", {class: "top"}, el("div", {class: "nm nmw"}, pimg(it.name, it.product_id, it.has_image, true), el("span", {}, it.name)), el("div", {class: "sum"}, fmt(it.sum))),
        el("div", {class: "hint"}, `${fmt(it.quantity)} × ${fmt(it.price)}`))),
      el("div", {class: "total"}, el("span", {}, "Jami"), el("span", {}, fmt(o.total) + " so'm")))];
  return [
    back,
    el("div", {class: "card"}, el("h3", {}, (D.kind ? (D.kind === "supply" ? "📥 Kirim № " : "📤 Chiqim № ") : "🧾 Buyurtma № ") + o.name),
      kv("Holat", o.state), kv("Sana", fmtMoment(o.moment)), kv("Kontragent", o.agent),
      kv("Tashkilot", o.org), kv("Ombor", o.store)),
    whenRow(D),
    D.kind ? null : commentCard(o, D),
    D.edit ? editItemsCard(D) : el("div", {class: "card"}, el("h3", {}, "🛒 Mahsulotlar"),
      o.items.map(it => el("div", {class: "item"},
        el("div", {class: "top"}, el("div", {class: "nm nmw"}, pimg(it.name, it.product_id, it.has_image, true), el("span", {}, it.name)), el("div", {class: "sum"}, fmt(it.sum))),
        el("div", {class: "hint"}, `${fmt(it.quantity)} × ${fmt(it.price)}` + (it.discount ? ` (−${it.discount}%)` : "")))),
      el("div", {class: "total"}, el("span", {}, "Jami"), el("span", {}, fmt(o.total) + " so'm")),
      o.has_demand ? el("div", {class: "hint", style: "margin-top:10px"}, "✅ Bu buyurtmaga otgruzka qilingan. O'zgartirsangiz, otgruzka ham yangilanadi.") : null,
      o.agent_id && !D.kind ? el("button", {class: "more", onclick: () => repeatOrder(o)}, "🔁 Shu zakazni takrorlash") : null,
      el("button", {class: "more", onclick: () => startEdit(D)}, "✏️ Soni va narxini o'zgartirish")),
    invoiceCard(D),
    shipOptsCard(D)
  ];
}

/* --- nakladnoy: chop etish (brauzerda ochiladi — u yerdan printerga) va Telegramga PDF --- */
async function printInvoice() {
  const D = S.od; if (!D || D.invBusy) return;
  D.invBusy = "print"; render();
  try {
    const r = await api(`/api/orders/${encodeURIComponent(D.id)}/invoice/link`, {method: "POST"});
    if (tg && tg.openLink) tg.openLink(r.url); else window.open(r.url, "_blank");
  } catch (e) { toast(e.message); }
  D.invBusy = null; render();
}
async function sendInvoice() {
  const D = S.od; if (!D || D.invBusy) return;
  D.invBusy = "send"; render();
  try {
    await api(`/api/orders/${encodeURIComponent(D.id)}/invoice/send`, {method: "POST"});
    toast("✅ Nakladnoy Telegramga yuborildi", true);
  } catch (e) { toast(e.message); }
  D.invBusy = null; render();
}
// Kirim/chiqim hujjati (zakazsiz) nakladnoyi: 🖨 brauzerda ochish, 📤 Telegramga PDF
async function docInvoice(type, id, mode) {
  if (S.docBusy) return;
  S.docBusy = id + mode; render();
  try {
    if (mode === "print") {
      const r = await api(`/api/docs/${type}/${encodeURIComponent(id)}/invoice/link`, {method: "POST"});
      if (tg && tg.openLink) tg.openLink(r.url); else window.open(r.url, "_blank");
    } else {
      await api(`/api/docs/${type}/${encodeURIComponent(id)}/invoice/send`, {method: "POST"});
      toast("✅ Nakladnoy Telegramga yuborildi", true);
    }
  } catch (e) { toast(e.message); }
  S.docBusy = null; render();
}
function docInvoiceBtns(type, id) {
  const busy = !!S.docBusy;
  const b = (mode, label, wait) => el("button", {class: "more", style: "flex:1;margin:0", disabled: busy,
    onclick: ev => { ev.stopPropagation(); docInvoice(type, id, mode); }}, S.docBusy === id + mode ? wait : label);
  return el("div", {style: "display:flex;gap:8px;margin-top:8px"}, b("print", "🖨 Chop etish", "Tayyorlanmoqda..."), b("send", "📤 Telegramga PDF", "Yuborilmoqda..."));
}
const NAK_TYPES = ["supply", "demand"];

function invoiceCard(D) {
  if (D.edit || !D.det.items.length) return null;
  if (D.kind) return el("div", {class: "card"}, el("h3", {}, "🧾 Nakladnoy"), docInvoiceBtns(D.kind, D.id),
    el("div", {class: "hint", style: "margin-top:8px"}, "Avval o'zgartirib, keyin chop eting — nakladnoy yangi ma'lumot bilan chiqadi."));
  const busy = D.invBusy;
  return el("div", {class: "card"}, el("h3", {}, "🧾 Nakladnoy"),
    el("div", {style: "display:flex;gap:8px"},
      el("button", {class: "more", style: "flex:1;margin:0", disabled: !!busy, onclick: printInvoice}, busy === "print" ? "Tayyorlanmoqda..." : "🖨 Chop etish"),
      el("button", {class: "more", style: "flex:1;margin:0", disabled: !!busy, onclick: sendInvoice}, busy === "send" ? "Yuborilmoqda..." : "📤 Telegramga PDF")),
    el("div", {class: "hint", style: "margin-top:8px"}, "Otgruzka bor bo'lsa — nakladnoy, bo'lmasa — zakaz varaqasi. «Chop etish» PDF ni brauzerda ochadi — u yerdan printerga yuborasiz. Havola 10 daqiqa amal qiladi."));
}

/* --- takrorlash: shu mijozga xuddi shu mahsulotlar bilan yangi zakaz (soni va narxini keyin o'zgartirsa bo'ladi) --- */
function repeatOrder(o) {
  newOrder({id: o.agent_id, name: o.agent});
  S.cart = o.items.filter(i => i.product_id).map(i => ({id: i.product_id, name: i.name, qty: i.quantity, price: i.price, image: i.has_image}));
  render();
  toast("🔁 Mahsulotlar ko'chirildi — kerak bo'lsa o'zgartiring", true);
}

/* --- zakaz pozitsiyalarini o'zgartirish (miqdor, narx, o'chirish) --- */
function startEdit(D) {
  prodQuery = ""; prodResults = null;
  D.edit = {busy: false, items: D.det.items.map(i => ({id: i.id, product_id: i.product_id, image: i.has_image, name: i.name, qty: i.quantity, price: i.price, discount: i.discount}))};
  render();
}
// zakazga mahsulot qo'shish (izohda mijoz so'ragan narsa): qidiruv natijasidan bosiladi
function addToEdit(p) {
  const E = S.od && S.od.edit; if (!E) return;
  const ex = E.items.find(i => i.product_id === p.id);
  if (ex) ex.qty = (Number(ex.qty) || 0) + 1;
  else E.items.push({id: null, product_id: p.id, image: !!p.image, name: p.name, qty: 1, price: p.price || 0, discount: 0, isNew: true});
  prodQuery = ""; prodResults = null;
  if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred("light");
  render();
}
const editTotal = E => E.items.reduce((s, i) => s + (Number(i.qty) || 0) * (Number(i.price) || 0) * (1 - (i.discount || 0) / 100), 0);

function editRow(E, it, idx, refresh) {
  const line = i => (Number(i.qty) || 0) * (Number(i.price) || 0) * (1 - (i.discount || 0) / 100);
  const sum = el("div", {class: "sum"}, fmt(line(it)));
  const upd = () => { sum.textContent = fmt(line(it)); refresh(); };
  const qty = el("input", {type: "number", inputmode: "decimal", min: "0", step: "any", value: it.qty,
    "aria-label": "Miqdor", oninput: e => { it.qty = e.target.value; upd(); }});
  const step = d => () => { it.qty = Math.max(0, Math.round(((Number(it.qty) || 0) + d) * 1000) / 1000); qty.value = it.qty; upd(); };
  return el("div", {class: "item"},
    el("div", {class: "top"}, el("div", {class: "nm nmw"}, pimg(it.name, it.product_id, it.image, true), el("span", {}, it.name, it.isNew ? el("span", {class: "tag", style: "margin-left:6px"}, "yangi") : null)),
      el("button", {class: "del", "aria-label": "O'chirish", onclick: () => {
        if (E.items.length < 2) { toast("Kamida bitta mahsulot qolishi kerak"); return; }
        E.items.splice(idx, 1); render(); }}, "×")),
    el("div", {class: "ctl"},
      el("div", {class: "stepper"}, el("button", {onclick: step(-1), "aria-label": "Kamaytirish"}, "−"), qty,
        el("button", {onclick: step(1), "aria-label": "Ko'paytirish"}, "+")),
      el("div", {class: "price"}, el("input", {type: "number", inputmode: "decimal", min: "0", step: "any", value: it.price,
        placeholder: "Narx", "aria-label": "Narx", oninput: e => { it.price = e.target.value; upd(); }})),
      sum));
}

function editItemsCard(D) {
  const E = D.edit;
  const total = el("span", {id: "edtotal"}, fmt(editTotal(E)) + " so'm");
  const refresh = () => { total.textContent = fmt(editTotal(E)) + " so'm"; };
  const q = prodQuery.trim();
  return el("div", {class: "card"}, el("h3", {}, "✏️ Mahsulotlarni o'zgartirish"),
    D.det.comment ? el("div", {class: "note", style: "margin-bottom:10px"}, "💬 Izoh: " + D.det.comment) : null,   // mijoz so'ragan narsa shu yerda ko'rinib tursin
    el("input", {"data-k": "prod", type: "search", placeholder: "➕ Mahsulot qo'shish: nom yoki artikul...", value: prodQuery,
      oninput: e => { prodQuery = e.target.value; prodSearch(prodQuery); }}),
    prodResults && prodResults.q === q ? (prodResults.rows.length ?
      el("div", {class: "list rail"}, prodResults.rows.map(p => el("div", {class: "row pcard", onclick: () => addToEdit(p)},
        pimg(p.name, p.id, p.image), el("div", {class: "pname"}, p.name), p.article ? el("div", {class: "sub"}, p.article) : null,
        el("div", {class: "pprice"}, p.price ? [fmt(p.price), el("small", {}, " so'm")] : "—"),
        el("div", {class: "plus"}, "+")))) :
      el("div", {class: "list"}, el("div", {class: "empty"}, "Hech narsa topilmadi"))) : null,
    el("div", {style: "margin-top:10px"}, E.items.map((it, i) => editRow(E, it, i, refresh))),
    el("div", {class: "total"}, el("span", {}, "Jami"), total),
    el("div", {style: "display:flex;gap:8px"},
      el("button", {class: "more", style: "flex:1;margin:12px 0 0", disabled: E.busy, onclick: () => { D.edit = null; prodQuery = ""; prodResults = null; render(); }}, "Bekor"),
      el("button", {class: "more", style: "flex:1;margin:12px 0 0", disabled: E.busy, onclick: saveItems}, E.busy ? "Saqlanmoqda..." : "Saqlash")));
}

async function saveItems() {
  const D = S.od, E = D.edit;
  if (E.items.some(i => !(Number(i.qty) > 0))) { toast("Miqdor noldan katta bo'lishi kerak"); return; }
  if (E.items.some(i => !(Number(i.price) >= 0) || i.price === "")) { toast("Narxni kiriting"); return; }
  if (D.det.has_demand && !(await confirmAsk(`№ ${D.det.name} zakaz allaqachon otgruzka qilingan.\nSaqlasangiz, otgruzka ham yangilanadi (ombor qoldig'i va summa o'zgaradi). Davom etasizmi?`))) return;
  E.busy = true; render();
  try {
    const det = await api(`${D.kind ? "/api/docs/" + D.kind : "/api/orders"}/${encodeURIComponent(D.id)}/items`, {method: "POST",
      body: {items: E.items.map(i => i.id ? {id: i.id, quantity: Number(i.qty), price: Number(i.price)}
                                         : {product_id: i.product_id, quantity: Number(i.qty), price: Number(i.price)})}});
    D.det = det; D.edit = null; prodQuery = ""; prodResults = null; toast(D.kind ? "✅ Hujjat o'zgartirildi" : "✅ Zakaz o'zgartirildi", true);
  } catch (e) { E.busy = false; toast(e.message); }
  render();
}

/* --- otgruzka sozlamalari: ombor va otgruzka holati --- */
function initShipOpts(D) {
  const o = D.det;
  D.shipStore = o.default_store_id || ((o.stores || [])[0] || {}).id || "";
  D.shipState = (o.demand_states || []).includes(o.demand_state) ? o.demand_state : ((o.demand_states || [])[0] || "");
}

function shipOptsCard(D) {
  const o = D.det;
  if (o.has_demand || !(o.stores || []).length || !(o.demand_states || []).length) return null;
  return el("div", {class: "card"}, el("h3", {}, "🚚 Otgruzka sozlamalari"),
    el("label", {class: "hint"}, "Ombor"),
    select(o.stores, D.shipStore, v => { D.shipStore = v; }, "Tanlang..."),
    el("label", {class: "hint", style: "display:block;margin-top:10px"}, "Otgruzka holati"),
    select(o.demand_states.map(n => ({id: n, name: n})), D.shipState, v => { D.shipState = v; }, "Tanlang..."),
    el("label", {class: "hint", style: "display:block;margin-top:10px"}, "🕒 Otgruzka sanasi va soati (bo'sh — hozir)"),
    el("input", {"data-k": "shipwhen", type: "datetime-local", value: D.shipWhen || "", oninput: e => { D.shipWhen = e.target.value; }}),
    el("div", {class: "hint", style: "margin-top:8px"}, "Narx va miqdorni yuqoridagi «Soni va narxini o'zgartirish» orqali o'zgartiring."));
}

function actionBar(actions) {
  const D = S.od;
  return el("div", {class: "bar"}, el("div", {class: "acts"}, actions.map((a, i) =>
    el("button", {class: i && actions.length > 1 ? "alt" : "", disabled: D.busy, onclick: () => runAction(a)},
      D.busy ? "..." : a.label))));
}

async function runAction(a) {
  const D = S.od, o = D.det;
  if (D.busy) return;
  const storeName = ((o.stores || []).find(x => x.id === D.shipStore) || {}).name || o.store;
  const dState = D.shipState || o.demand_state;
  const ask = a.do === "ship"
    ? `№ ${o.name} buyurtmaga otgruzka yaratilsinmi?\n🏢 ${o.org}\n🏬 ${storeName}\nOtgruzka holati «${dState}» bo'ladi.` +
      (a.promote ? `\nZakaz avtomatik «Собран» holatiga o'tadi.` : "")
    : `№ ${o.name} buyurtma «${a.state}» holatiga o'tkazilsinmi?`;
  if (!(await confirmAsk(ask))) return;
  D.busy = true; render();
  try {
    if (a.do === "ship") {
      const r = await api(`/api/orders/${encodeURIComponent(D.id)}/ship`, {method: "POST",
        body: {store_id: D.shipStore || undefined, state: D.shipState || undefined, promote: !!a.promote, moment: D.shipWhen || undefined}});
      toast(`✅ Otgruzka № ${r.name} yaratildi (${r.state})`, true);
    } else {
      await api(`/api/orders/${encodeURIComponent(D.id)}/state`, {method: "POST", body: {state: a.state}});
      toast(a.state === "Собран" ? "📦 Собран qilindi — endi «Yangi» bo'limida (otgruzka kutayotganlar)" : "✔️ Holat: " + a.state, true);
    }
    closeOrder(); return;
  } catch (e) { toast(e.message); }
  D.busy = false; render();
}

