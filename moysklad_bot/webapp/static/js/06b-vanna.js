/* 06b-vanna.js — Vanna: kafelardagi vannalar hisobi (faqat dona).
   Kafe qo'shiladi (nomi + hozirgi soni) -> Отгрузка'dagi vannalarni bot o'zi qo'shadi -> qaytganini shu yerda yozasiz.
   Mini App bir nechta oddiy <script> fayliga bo'lingan: hammasi index.html dagi tartibda yuklanadi va umumiy o'zgaruvchilarni (S, tg, el, render...) bo'lishadi. */
"use strict";
S.vn = {data: null, loading: false, err: null, tok: 0, q: "", cafe: null, add: null, conf: null};

const vnWhen = ts => ts ? new Date(ts * 1000).toLocaleString("ru-RU", {timeZone: "Asia/Tashkent", day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit"}) : "";
const vnAdmin = () => S.role === "admin";
const VN_KIND = {start: ["🟢", "Boshlang'ich"], set: ["🔢", "Sanab chiqildi"], return: ["↩️", "Qaytdi"]};

function resetVanna() { Object.assign(S.vn, {cafe: null, add: null, conf: null, tok: S.vn.tok + 1}); loadVanna(false); }

async function loadVanna(refresh) {
  const V = S.vn, my = ++V.tok;
  V.loading = true; V.err = null; render();
  try {
    const d = await api("/api/vanna" + (refresh ? "?refresh=1" : ""));
    if (my !== V.tok) return;
    V.data = d;
  } catch (e) {
    if (my !== V.tok) return;
    V.err = e.message;
  }
  V.loading = false; render();
}

function vannaView() {
  const V = S.vn;
  if (V.add) return vnAddView();
  if (V.cafe) return vnCafeView();
  if (V.data === null && !V.loading && !V.err) setTimeout(() => loadVanna(false), 0);
  const q = V.q.trim().toLowerCase();
  const rows = V.data ? V.data.rows.filter(r => !q || r.label.toLowerCase().includes(q) || r.agent_name.toLowerCase().includes(q)) : null;
  return [
    el("button", {class: "newbtn", onclick: vnAddOpen}, "➕ Kafe qo'shish"),
    V.data && V.data.rows.length ? el("div", {class: "stats"},
      el("div", {class: "stat"}, el("b", {}, String(V.data.total)), el("span", {}, "vanna kafelarda")),
      el("div", {class: "stat"}, el("b", {}, String(V.data.rows.length)), el("span", {}, "kafe"))) : null,
    el("div", {class: "card"},
      el("h3", {}, "🍨 Kafelardagi vannalar"),
      V.data && V.data.rows.length > 5 ? el("input", {"data-k": "vnq", type: "search", placeholder: "Kafe nomi bo'yicha qidiring...", value: V.q,
        style: "margin-bottom:8px", oninput: e => { V.q = e.target.value; render(); }}) : null,
      V.data === null ? (V.err ? el("div", {class: "err"}, "⚠️ " + V.err, el("button", {class: "more", onclick: () => loadVanna(true)}, "Qayta urinish"))
        : spinner("Otgruzkalar hisoblanmoqda...")) :
      [V.data.error ? el("div", {class: "hint", style: "margin-bottom:8px"}, "⚠️ Otgruzkalar o'qilmadi, son eskirgan bo'lishi mumkin: " + V.data.error) : null,
       !rows.length ? el("div", {class: "empty"}, q ? "Kafe topilmadi" : "Hali kafe yo'q. «➕ Kafe qo'shish» ni bosing: nomi va hozir nechta vanna borligi.") :
         el("div", {class: "list"}, rows.slice().sort((a, b) => b.current - a.current).map(vnRow)),
       el("button", {class: "more", disabled: V.loading, onclick: () => loadVanna(true)}, V.loading ? "Yangilanmoqda..." : "🔄 Yangilash")]),
    vnAdmin() && V.data ? vnConfCard() : null,
  ];
}

function vnRow(r) {
  const sub = [r.given ? "+" + r.given + " berildi" : "", r.returned ? "−" + r.returned + " qaytdi" : ""].filter(Boolean).join(" · ");
  return el("div", {class: "row", onclick: () => vnOpen(r.id)},
    el("div", {class: "ico t-cust"}, "☕"),
    el("div", {class: "grow"}, el("div", {class: "name"}, r.label),
      el("div", {class: "sub"}, sub || ("boshlang'ich: " + r.base + " ta"))),
    el("div", {class: "end col"}, el("span", {class: "cnt", style: r.current < 0 ? "color:var(--danger)" : ""}, r.current + " ta")));
}

/* ---------- yangi kafe ---------- */
function vnAddOpen() {
  S.vn.add = {q: "", found: null, searching: false, agent: null, label: "", qty: "", busy: false, rid: uuid(), tok: 0};
  render(); window.scrollTo(0, 0);
}
const vnSearch = debounce(async () => {
  const A = S.vn.add; if (!A) return;
  const q = A.q.trim(), my = ++A.tok;
  if (q.length < 2) { A.found = null; A.searching = false; return render(); }
  A.searching = true; render();
  try { const r = await api("/api/counterparties?q=" + encodeURIComponent(q)); if (my === A.tok) A.found = r; }
  catch (e) { if (my === A.tok) { A.found = []; toast(e.message); } }
  if (my === A.tok) { A.searching = false; render(); }
}, 350);

function vnAddView() {
  const A = S.vn.add;
  return el("div", {class: "card"},
    el("h3", {}, "➕ Yangi kafe"),
    el("div", {class: "hint", style: "margin-bottom:10px"}, "Kafeni MoySklad'dagi kontragentdan tanlang: shu kontragentga qilingan Отгрузка'dagi vannalar o'zi qo'shiladi."),
    A.agent ? el("div", {class: "row"}, el("div", {class: "ico t-cust"}, "👤"),
        el("div", {class: "grow"}, el("div", {class: "name"}, A.agent.name), el("div", {class: "sub"}, "MoySklad kontragenti")),
        el("button", {class: "pill", onclick: () => { A.agent = null; render(); }}, "O'zgartirish")) :
      [el("input", {"data-k": "vnaq", type: "search", placeholder: "Kontragent nomi (kamida 2 harf)...", value: A.q,
         oninput: e => { A.q = e.target.value; vnSearch(); }}),
       A.searching ? spinner("Qidirilmoqda...") :
       A.found && !A.found.length ? el("div", {class: "empty"}, "Topilmadi — boshqacha yozib ko'ring") :
       A.found ? el("div", {class: "list", style: "margin-top:8px"}, A.found.map(c => el("div", {class: "row", onclick: () => {
         A.agent = c; if (!A.label.trim()) A.label = c.name; render();
       }}, el("div", {class: "grow"}, el("div", {class: "name"}, c.name))))) : null],
    el("label", {class: "hint", style: "display:block;margin:12px 0 4px"}, "Kafening to'liq nomi"),
    el("input", {"data-k": "vnal", type: "text", placeholder: "Masalan: Bahor kafe, Chilonzor 9-kvartal", value: A.label,
      oninput: e => { A.label = e.target.value; }}),
    el("label", {class: "hint", style: "display:block;margin:12px 0 4px"}, "Hozir kafeda nechta vanna bor"),
    el("input", {"data-k": "vnaqty", type: "number", inputmode: "numeric", min: "0", step: "1", placeholder: "0", value: A.qty,
      oninput: e => { A.qty = e.target.value; }}),
    el("button", {class: "newbtn", style: "margin-top:14px", disabled: A.busy, onclick: vnAddSave}, A.busy ? "Saqlanmoqda..." : "✓ Saqlash"),
    el("button", {class: "more", onclick: () => { S.vn.add = null; render(); }}, "Bekor qilish"));
}

async function vnAddSave() {
  const A = S.vn.add; if (!A || A.busy) return;
  if (!A.agent) return toast("MoySklad kontragentini tanlang");
  if (!A.label.trim()) return toast("Kafe nomini yozing");
  if (A.qty === "" || !(Number(A.qty) >= 0) || !Number.isInteger(Number(A.qty))) return toast("Vanna sonini butun son bilan yozing (bo'lmasa 0)");
  A.busy = true; render();
  try {
    const d = await api("/api/vanna/cafes", {method: "POST", body: {agent_id: A.agent.id, agent_name: A.agent.name, label: A.label, qty: Number(A.qty), rid: A.rid}});
    S.vn.add = null; S.vn.data = null;
    S.vn.cafe = {id: d.cafe.id, data: d, err: null, loading: false, qty: "", note: "", busy: false};
    toast("Kafe qo'shildi", true);
  } catch (e) { A.busy = false; toast(e.message); }
  render();
}

/* ---------- bitta kafe ---------- */
async function vnOpen(id, refresh) {
  const keep = S.vn.cafe && S.vn.cafe.id === id ? S.vn.cafe : null;
  S.vn.cafe = keep || {id, data: null, err: null, loading: true, qty: "", note: "", busy: false};
  S.vn.cafe.loading = true; render(); if (!keep) window.scrollTo(0, 0);
  try { S.vn.cafe.data = await api("/api/vanna/cafes/" + id + (refresh ? "?refresh=1" : "")); S.vn.cafe.err = null; }
  catch (e) { S.vn.cafe.err = e.message; }
  S.vn.cafe.loading = false; render();
}
function vnClose() { S.vn.cafe = null; loadVanna(false); }

function vnCafeView() {
  const C = S.vn.cafe, d = C.data;
  if (!d) return el("div", {class: "card"}, C.err ? el("div", {class: "err"}, "⚠️ " + C.err) : spinner());
  const kv = (k, v) => el("div", {class: "kv"}, el("span", {}, k), el("b", {}, v));
  return [
    el("div", {class: "card"},
      el("h3", {}, "☕ " + d.cafe.label),
      d.cafe.agent_name !== d.cafe.label ? el("div", {class: "hint"}, "MoySklad: " + d.cafe.agent_name) : null,
      el("div", {class: "stats", style: "margin:12px 0"},
        el("div", {class: "stat"}, el("b", {style: d.current < 0 ? "color:var(--danger)" : ""}, String(d.current)), el("span", {}, "vanna hozir kafeda"))),
      kv("Boshlang'ich (" + vnWhen(d.base_at) + ")", d.base + " ta"),
      kv("Berildi (Отгрузка)", "+" + d.given + " ta"),
      kv("Qaytdi", "−" + d.returned + " ta"),
      d.error ? el("div", {class: "hint", style: "margin-top:8px"}, "⚠️ Otgruzkalar o'qilmadi: " + d.error) : null,
      d.current < 0 ? el("div", {class: "hint", style: "margin-top:8px"}, "Son minusda: qaytgan vannalar berilganidan ko'p yozilgan yoki otgruzka hali MoySklad'da yo'q. Kafeda sanab «Sanab chiqdim» bilan to'g'rilang.") : null),
    el("div", {class: "card"},
      el("h3", {}, "✍️ Yozish"),
      el("input", {"data-k": "vnqty", type: "number", inputmode: "numeric", min: "0", step: "1", placeholder: "Vanna soni", value: C.qty,
        oninput: e => { C.qty = e.target.value; }}),
      el("input", {"data-k": "vnnote", type: "text", placeholder: "Izoh (ixtiyoriy)", value: C.note, style: "margin-top:8px",
        oninput: e => { C.note = e.target.value; }}),
      el("div", {class: "seg two", style: "margin-top:10px"},
        el("button", {disabled: C.busy, onclick: () => vnEvent("return")}, "↩️ Qaytdi"),
        el("button", {disabled: C.busy, onclick: () => vnEvent("set")}, "🔢 Sanab chiqdim")),
      el("div", {class: "hint", style: "margin-top:8px"}, "«Qaytdi» — kafedan qaytib kelgan vannalar soni. «Sanab chiqdim» — kafeda hozir sanagan son (hisob shundan qayta boshlanadi).")),
    el("div", {class: "card"},
      el("h3", {}, "🕘 Tarix"),
      !d.history.length ? el("div", {class: "empty"}, "Hali yozuv yo'q") : el("div", {class: "list"}, d.history.map(vnHistRow)),
      el("button", {class: "more", disabled: C.loading, onclick: () => vnOpen(C.id, true)}, C.loading ? "Yangilanmoqda..." : "🔄 Yangilash")),
    vnAdmin() ? el("div", {class: "card"},
      el("button", {class: "more", onclick: vnRename}, "✏️ Nomini o'zgartirish"),
      el("button", {class: "more", style: "color:var(--danger)", onclick: vnDeleteCafe}, "🗑 Ro'yxatdan olib tashlash")) : null,
    el("button", {class: "more", onclick: vnClose}, "‹ Kafelar ro'yxati"),
  ];
}

function vnHistRow(h) {
  if (h.type === "ship") {
    return el("div", {class: "row"}, el("div", {class: "ico"}, "📤"),
      el("div", {class: "grow"}, el("div", {class: "name"}, "Отгрузка №" + h.name),
        el("div", {class: "sub"}, vnWhen(h.at) + " · " + h.items.map(i => i.name + " " + i.qty).join(", "))),
      el("div", {class: "end"}, el("span", {class: "cnt"}, "+" + h.qty)));
  }
  const sign = h.kind === "return" ? "−" : "=";
  const first = S.vn.cafe.data.history.filter(x => x.type === "event").every(x => x.id >= h.id);
  const [emo, name] = VN_KIND[h.kind] || ["•", h.kind];
  return el("div", {class: "row"}, el("div", {class: "ico"}, emo),
    el("div", {class: "grow"}, el("div", {class: "name"}, name),
      el("div", {class: "sub"}, vnWhen(h.at) + (h.user ? " · " + h.user : "") + (h.note ? " · " + h.note : ""))),
    el("div", {class: "end"}, el("span", {class: "cnt"}, sign + h.qty),
      vnAdmin() && !first ? el("button", {class: "pill", "aria-label": "O'chirish", onclick: () => vnDelEvent(h)}, "✕") : null));
}

async function vnEvent(kind) {
  const C = S.vn.cafe; if (!C || C.busy) return;
  const q = Number(C.qty);
  if (C.qty === "" || !Number.isInteger(q) || q < 0 || (kind === "return" && q === 0)) return toast("Vanna sonini butun son bilan yozing");
  const msg = kind === "return" ? `«${C.data.cafe.label}» dan ${q} ta vanna qaytdi. Yozilsinmi?`
    : `«${C.data.cafe.label}» da hozir ${q} ta vanna bor (sanab chiqildi). Hisob shundan qayta boshlanadi. Yozilsinmi?`;
  if (!(await confirmAsk(msg))) return;
  C.busy = true; render();
  try {
    C.data = await api("/api/vanna/cafes/" + C.id + "/events", {method: "POST", body: {kind, qty: q, note: C.note, rid: uuid()}});
    C.qty = ""; C.note = ""; S.vn.data = null;
    toast(kind === "return" ? "Qaytgan vannalar yozildi" : "Sanalgan son yozildi", true);
  } catch (e) { toast(e.message); }
  C.busy = false; render();
}

async function vnDelEvent(h) {
  if (!(await confirmAsk(`${(VN_KIND[h.kind] || ["", h.kind])[1]}: ${h.qty} ta (${vnWhen(h.at)}) yozuvini o'chirasizmi?`))) return;
  try { S.vn.cafe.data = await api("/api/vanna/events/" + h.id, {method: "DELETE"}); S.vn.data = null; toast("O'chirildi", true); }
  catch (e) { toast(e.message); }
  render();
}

async function vnRename() {
  const C = S.vn.cafe, label = window.prompt("Kafening yangi nomi:", C.data.cafe.label);
  if (!label || !label.trim()) return;
  try { C.data = await api("/api/vanna/cafes/" + C.id + "/rename", {method: "POST", body: {label}}); S.vn.data = null; }
  catch (e) { toast(e.message); }
  render();
}

async function vnDeleteCafe() {
  const C = S.vn.cafe;
  if (!(await confirmAsk(`«${C.data.cafe.label}» vanna hisobidan olib tashlansinmi? Uning tarixi ham o'chadi.`))) return;
  try { await api("/api/vanna/cafes/" + C.id, {method: "DELETE"}); toast("Olib tashlandi", true); vnClose(); }
  catch (e) { toast(e.message); }
}

/* ---------- admin: qaysi tovarlar «vanna» ---------- */
function vnConfCard() {
  const V = S.vn, s = V.data.settings;
  if (!V.conf) {
    const what = s.products.length ? s.products.map(p => p.name).join(", ") : "nomida «" + s.keywords.join("», «") + "» bor tovarlar";
    return el("div", {class: "card"}, el("h3", {}, "⚙️ Vanna deb sanaladigan tovarlar"),
      el("div", {class: "hint"}, what),
      el("button", {class: "more", onclick: () => { V.conf = {kw: s.keywords.join(", "), products: s.products.slice(), q: "", found: null, busy: false, tok: 0}; render(); }}, "O'zgartirish"));
  }
  const F = V.conf;
  return el("div", {class: "card"}, el("h3", {}, "⚙️ Vanna deb sanaladigan tovarlar"),
    el("div", {class: "hint", style: "margin-bottom:8px"}, "Tovar tanlansa — faqat shular sanaladi. Tanlanmasa — nomida kalit so'z bor tovarlar."),
    F.products.length ? el("div", {class: "list"}, F.products.map((p, i) => el("div", {class: "row"},
      el("div", {class: "grow"}, el("div", {class: "name"}, p.name)),
      el("button", {class: "pill", onclick: () => { F.products.splice(i, 1); render(); }}, "✕")))) : null,
    el("input", {"data-k": "vnpq", type: "search", placeholder: "Tovar qidirish...", value: F.q, style: "margin-top:8px",
      oninput: e => { F.q = e.target.value; vnProdSearch(); }}),
    F.found ? el("div", {class: "list", style: "margin-top:6px"}, F.found.map(p => el("div", {class: "row", onclick: () => {
      if (!F.products.some(x => x.id === p.id)) F.products.push(p); F.q = ""; F.found = null; render();
    }}, el("div", {class: "grow"}, el("div", {class: "name"}, p.name)), el("span", {class: "hint"}, "+")))) : null,
    el("label", {class: "hint", style: "display:block;margin:12px 0 4px"}, "Kalit so'zlar (vergul bilan)"),
    el("input", {"data-k": "vnkw", type: "text", value: F.kw, oninput: e => { F.kw = e.target.value; }}),
    el("button", {class: "newbtn", style: "margin-top:12px", disabled: F.busy, onclick: vnConfSave}, F.busy ? "Saqlanmoqda..." : "✓ Saqlash"),
    el("button", {class: "more", onclick: () => { V.conf = null; render(); }}, "Bekor qilish"));
}
const vnProdSearch = debounce(async () => {
  const F = S.vn.conf; if (!F) return;
  const q = F.q.trim(), my = ++F.tok;
  if (q.length < 2) { F.found = null; return render(); }
  try { const r = await api("/api/vanna/products?q=" + encodeURIComponent(q)); if (my === F.tok) F.found = r; }
  catch (e) { if (my === F.tok) toast(e.message); }
  render();
}, 350);
async function vnConfSave() {
  const F = S.vn.conf; F.busy = true; render();
  try {
    await api("/api/vanna/settings", {method: "POST", body: {keywords: F.kw, products: F.products}});
    S.vn.conf = null; toast("Saqlandi", true); loadVanna(true);
  } catch (e) { F.busy = false; toast(e.message); render(); }
}
