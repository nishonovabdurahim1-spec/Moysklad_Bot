/* 01-asos.js — Asos: Telegram, yordamchilar, holat (S), chizish (render), Telegram tugmalari, rang mavzusi, Hujjat bo'limi.
   Mini App bir nechta oddiy <script> fayliga bo'lingan: hammasi index.html dagi tartibda yuklanadi va umumiy o'zgaruvchilarni (S, tg, el, render...) bo'lishadi. */
"use strict";
const tg = window.Telegram && window.Telegram.WebApp;
if (tg) {
  tg.ready(); tg.expand();
  // Telegram oynasining yuqori/pastki qismini brend ranglariga moslash (eski versiyalarda jim o'tadi)
  for (const [fn, color] of [["setHeaderColor", "#F6F3FF"], ["setBackgroundColor", "#F6F3FF"], ["setBottomBarColor", "#F6F3FF"]]) {
    try { if (tg[fn]) tg[fn](color); } catch (_) { /* qo'llab-quvvatlanmaydi */ }
  }
}

/* ---------- yordamchilar ---------- */
const $app = document.getElementById("app");
const fmt = n => Number(n || 0).toLocaleString("ru-RU", {maximumFractionDigits: 2});
const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2));
const DIRS = {supply: "📥 Kirim", demand: "📤 Chiqim", loss: "🗑️ Списание", customerorder: "🧾 Zakaz"};
const DIR_META = {
  supply: {emoji: "📥", icon: "in", title: "Kirim", cap: "Postavshikdan"},
  demand: {emoji: "📤", icon: "out", title: "Chiqim", cap: "Mijozga"},
  loss: {emoji: "🗑️", icon: "trash", title: "Списание", cap: "Hisobdan chiqarish"},
  customerorder: {emoji: "🧾", icon: "ord", title: "Zakaz", cap: "Mijoz buyurtmasi"},
};
// Faqat o'zimizning doimiy SVG chizmalari (foydalanuvchi ma'lumoti emas) — xavfsiz.
// class="f" — duoton mavzularda yarim shaffof to'ldiriladigan qism (boshqa mavzularda ko'rinmaydi).
const ICONS = {
  home: '<path d="M4 11l8-7 8 7v9h-5v-6H9v6H4z"/>',
  chev: '<path d="M9 6l6 6-6 6"/>',
  bolt: '<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>',
  bag: '<path d="M5 8h14l-1 12H6z"/><path d="M9 8V6a3 3 0 0 1 6 0v2"/>',
  ruler: '<path d="M3 15L15 3l6 6L9 21z"/><path d="M7 11l2 2M10 8l2 2M13 5l2 2"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  doc: '<path class="f" d="M7 3h7l5 5v13H7z"/><path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/><path d="M10 13h6M10 17h6"/>',
  stock: '<path class="f" d="M3 8l9-5 9 5v8l-9 5-9-5z"/><path d="M3 8l9-5 9 5v8l-9 5-9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/>',
  hist: '<circle class="f" cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  logo: '<path class="f" d="M3 9l9-5 9 5-9 5z"/><path d="M3 9l9-5 9 5-9 5z"/><path d="M3 9v7l9 5 9-5V9"/>',
  cart: '<path class="f" d="M6.2 7H21l-2.8 8H7.4z"/><path d="M3 4h2.2l2.2 11h10.8L21 7H6.2"/><circle cx="9" cy="19.5" r="1.6"/><circle cx="17" cy="19.5" r="1.6"/>',
  ord: '<path class="f" d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6"/>',
  sun: '<circle class="f" cx="12" cy="12" r="4"/><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path class="f" d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
  count: '<path class="f" d="M5.5 5.5h13v15h-13z"/><path d="M9 4h6v3H9z"/><path d="M7 5.5H5.5v15h13v-15H17"/><path d="M9 13.5l2 2 4-4.5"/>',
  move: '<path d="M4 9h15M15.5 5.5L19 9l-3.5 3.5"/><path d="M20 15H5M8.5 11.5L5 15l3.5 3.5"/>',
  // muzqaymoq vannasi: qopqoqli idish va ustida shar — «Vanna» bo'limi
  vanna: '<path class="f" d="M5 11h14l-1.6 9H6.6z"/><path d="M5 11h14l-1.6 9H6.6z"/><path d="M3.5 11h17"/><path d="M7.5 11a4.5 4.5 0 0 1 9 0"/><path d="M9 15.5h6"/>',
  // yuk mashinasi — «Viloyat» (viloyatga jo'natish)
  truck: '<path class="f" d="M2 6h11v10H2z"/><path d="M2 6h11v10H2z"/><path d="M13 9.5h4l3.5 3.5v3H13z"/><circle cx="6" cy="17.5" r="1.9"/><circle cx="17" cy="17.5" r="1.9"/>',
  // aylana strelkalar — «Abarot» (kunlik aylanma)
  back: '<path d="M15 5l-7 7 7 7"/>',
  turn: '<path d="M20 12a8 8 0 0 1-14.2 5"/><path d="M4 12a8 8 0 0 1 14.2-5"/><path d="M18.5 3v4.2h-4.2M5.5 21v-4.2h4.2"/>',
  cust: '<circle class="f" cx="9" cy="8" r="3.2"/><circle cx="9" cy="8" r="3.2"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6"/><circle cx="17" cy="9" r="2.4"/><path d="M16 14.2c2.9.3 5 2.6 5 5.8"/>',
  palette: '<path class="f" d="M12 3a9 9 0 1 0 0 18c1.4 0 2-1 2-2 0-1.5-1.3-1.8-1.3-3 0-1.1.9-2 2-2H17a4 4 0 0 0 4-4c0-4-4-7-9-7z"/><path d="M12 3a9 9 0 1 0 0 18c1.4 0 2-1 2-2 0-1.5-1.3-1.8-1.3-3 0-1.1.9-2 2-2H17a4 4 0 0 0 4-4c0-4-4-7-9-7z"/><circle cx="7.5" cy="11" r="1"/><circle cx="10" cy="7" r="1"/><circle cx="15" cy="7.5" r="1"/>',
  org: '<path class="f" d="M4 21V5l8-2v18z"/><path d="M4 21V5l8-2v18M12 9h8v12M3 21h18M8 8v.01M8 12v.01M8 16v.01M16 13v.01M16 17v.01"/>',
  store: '<path class="f" d="M3 21V9l9-6 9 6v12z"/><path d="M3 21V9l9-6 9 6v12"/><path d="M7 21v-8h10v8M7 17h10"/>',
  card: '<rect class="f" x="2.5" y="5" width="19" height="14" rx="2"/><rect x="2.5" y="5" width="19" height="14" rx="2"/><path d="M2.5 10h19M6 15h4"/>',
  clock: '<rect class="f" x="3" y="5" width="18" height="16" rx="2"/><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  user: '<circle class="f" cx="12" cy="8" r="4"/><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7"/>',
  note: '<path class="f" d="M4 20l1-4L16 5l3 3L8 19z"/><path d="M4 20l1-4L16 5l3 3L8 19zM14 7l3 3"/>',
  in: '<path class="f" d="M4 14h4l1.5 3h5L16 14h4v6H4z"/><path d="M12 3v10M8 9l4 4 4-4"/><path d="M4 14h4l1.5 3h5L16 14h4v6H4z"/>',
  out: '<path class="f" d="M4 14h4l1.5 3h5L16 14h4v6H4z"/><path d="M12 13V3M8 7l4-4 4 4"/><path d="M4 14h4l1.5 3h5L16 14h4v6H4z"/>',
  trash: '<path class="f" d="M6 7h12l-1 14H7z"/><path d="M4 7h16M10 7V4h4v3M6 7l1 14h10l1-14M10 11v6M14 11v6"/>',
};
function icon(name, cls) {
  const n = document.createElement("span");
  n.className = "svg" + (cls ? " " + cls : "");
  n.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;
  return n;
}
// «Orqaga» tugmasi hamma sahifada bir xil: rangli doirada strelka va yozuv
const backBtn = (onclick, extra) => el("button", Object.assign({class: "ghost bk", onclick}, extra || {}), el("span", {class: "ar"}, icon("back")), "Orqaga");
// Ikonka + matn (emoji o'rniga): sozlamalar, sarlavhalar
// Bo'lim sarlavhasi: «Orqaga» + nom (bir qatorda, uzilmaydi) va ostida kichik izoh — tor telefon ekranida ham chiroyli
const viewHead = (onBack, title, sub) => el("div", {style: "display:flex;align-items:center;gap:10px;margin:0 0 10px;min-width:0"},
  onBack ? backBtn(onBack, {style: "margin:0;flex:none"}) : null,
  el("div", {style: "min-width:0;flex:1"},
    el("div", {style: "font-weight:800;font-size:18px;line-height:1.2;white-space:nowrap;overflow:hidden;text-overflow:ellipsis"}, title),
    sub ? el("div", {class: "hint", style: "margin:2px 0 0;line-height:1.25;white-space:nowrap;overflow:hidden;text-overflow:ellipsis"}, sub) : null));
const lbl = (name, text) => el("span", {class: "lbl"}, icon(name, "sm"), text);
// Rasm yo'q mahsulotlar foni — tanlangan mavzu ranglaridan
const PASTELS = ["linear-gradient(145deg,color-mix(in srgb,var(--coral) 18%,#fff),color-mix(in srgb,var(--coral) 38%,#fff))",
  "linear-gradient(145deg,color-mix(in srgb,var(--vio) 14%,#fff),color-mix(in srgb,var(--vio) 30%,#fff))",
  "linear-gradient(145deg,color-mix(in srgb,var(--navy) 8%,#fff),color-mix(in srgb,var(--navy) 18%,#fff))"];
/* Mahsulot rasmlari: MoySklad'dagi rasm serverimiz orqali olinadi (token yopiq qoladi).
   Bir vaqtda 4 tadan ko'p so'rov yuborilmaydi, natija sessiya davomida eslab qolinadi. */
const imgCache = new Map();           // mahsulot ID -> Promise<blob URL | null>
let imgActive = 0; const imgQueue = [];
function imgPump() {
  while (imgActive < 4 && imgQueue.length) {
    const job = imgQueue.shift(); imgActive++;
    job().finally(() => { imgActive--; imgPump(); });
  }
}
function imgUrl(id) {
  if (!imgCache.has(id)) imgCache.set(id, new Promise(resolve => {
    imgQueue.push(() => fetch("/api/product-image/" + encodeURIComponent(id), {headers: {"Authorization": "tma " + (tg ? tg.initData : "")}})
      .then(r => r.ok ? r.blob() : null).then(b => { if (!b) imgCache.delete(id); resolve(b ? URL.createObjectURL(b) : null); }).catch(() => { imgCache.delete(id); resolve(null); }));
    imgPump();
  }));
  return imgCache.get(id);
}
// id va has — rasm bor bo'lsa ko'rsatiladi, aks holda (yoki yuklanmasa) nomning bosh harfi
function pimg(name, id, has, small) {
  let h = 0; for (const c of String(name)) h = (h * 31 + c.codePointAt(0)) >>> 0;
  const d = el("div", {class: "pimg" + (small ? " sm" : ""), style: "background:" + PASTELS[h % 3]}, (String(name).trim()[0] || "?").toUpperCase());
  if (id && has) imgUrl(id).then(u => { if (u) { d.textContent = ""; d.style.background = "none"; d.append(el("img", {src: u, alt: String(name)})); } });
  return d;
}

/* XSS-xavfsiz DOM yasovchi: matn doim textContent orqali qo'yiladi */
// Jiddiy (premium) ko'rinish: matn boshidagi emoji olib tashlanadi — interfeysda faqat so'z va chiziqli ikonkalar
const LEAD_EMOJI = /^(?:[\p{Extended_Pictographic}\u{1F1E6}-\u{1F1FF}\uFE0F\u200D\u20E3]+\s*)+/u;
const plainText = (t) => typeof t === "string" ? t.replace(LEAD_EMOJI, "") : t;
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k === "class") n.className = v;
    else if (k === "value") n.value = v;
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) n.append(kid.nodeType ? kid : document.createTextNode(plainText(kid)));
  return n;
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || "GET",
    headers: {"Authorization": "tma " + (tg ? tg.initData : ""), "Content-Type": "application/json"},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch (_) {}
  if (!res.ok) throw new Error((data && data.error) || ("Xatolik (" + res.status + ")"));
  return data;
}

let toastTimer;
function toast(msg, ok) {
  document.querySelectorAll(".toast").forEach(t => t.remove());
  const t = el("div", {class: "toast" + (ok ? " ok" : ""), role: "alert"}, msg);
  document.body.append(t);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.remove(), 3500);
  if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred(ok ? "success" : "error");
}

function debounce(fn, ms = 300) {
  let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

/* ---------- holat ---------- */
/* Oxirgi ro'yxatlar telefon xotirasida saqlanadi: ilova ochilishi bilan ko'rinadi, yangisi fonda keladi */
const Cache = {
  get(k) { try { const v = JSON.parse(localStorage.getItem("ms_" + k) || "null"); return v && Date.now() - v.t < 864e5 ? v.d : null; } catch (e) { return null; } },
  set(k, d) { try { localStorage.setItem("ms_" + k, JSON.stringify({t: Date.now(), d})); } catch (e) { /* xotira to'la yoki yopiq — muhim emas */ } },
};
const S = {
  boot: null, tab: "doc", dir: "demand", orgId: null, storeId: null, payId: null,
  cp: null, cart: [], comment: "", when: "", rid: uuid(), sending: false, done: null,
  stockStore: "", stockQ: "", stockRes: null, stockMode: "view", stockTbl: null, stockFilter: "all", stockOpen: "", stockTblWant: false, cnt: {vals: {}, names: {}, src: {}, mvTo: "", mprev: null, prev: null, done: null, busy: false, hist: null},
  ship: {rows: null, fresh: [], sum: null, loading: false, err: null, tok: 0},
  ord: {state: "all", q: "", rows: null, states: [], loading: false, err: null, tok: 0},
  dem: {q: "", from: "", to: "", rows: null, loading: false, err: null, tok: 0},
  docBusy: null,
  cm: {text: "", items: null, busy: false, teach: null, list: null, showList: false, q: "", found: []},
  std: {list: null, chk: null, checking: false, q: "", sel: null, found: [], busy: false, err: null},
  ab: {date: "", data: null, loading: false, err: null, tok: 0, view: "p", open: null, stale: false},
  vl: {open: false, tab: "new", branch: "", agentId: "", text: "", date: "", res: null, busy: false, picks: {}, groups: {}, rid: uuid(), tok: 0, log: [],
       list: null, branches: [], q: "", flt: "all", bq: "", bflt: "all", sel: null, found: [], chk: null, checking: false, err: null, bsel: null},   // Viloyat nakladnoylari
  fu: {open: false, text: "", res: null, busy: false, picks: {}, rids: {}, log: [], tok: 0, all: false, names: null, q: ""},   // Feed Up tezkor zakaz
  mk: {open: false, tab: "prod", data: null, err: null, busy: false, loading: false, edit: null, q: "", found: [], newArt: "", newName: "", newCode: "", newAgent: "", res: null},   // Makro: filial va artikullarni o'rgatish
  sobran: false, orgAuto: false, orgSaved: null,    // zakaz: «Darhol Собран» belgisi, tashkilot avtomatik tanlandimi
  zv: "ship",         // «Zakaz» bo'limi: ship = yangi zakazlar, dem = otgruzkalar, all = hamma buyurtmalar
  od: null,           // ochiq buyurtma tafsiloti
  cu: {days: 30, q: "", data: null, loading: false, err: null, tok: 0},
  cd: null,           // ochiq mijoz tafsiloti
  hist: {mode: "own", type: "", mine: false, rows: null, more: false, n: 20, loading: false, err: null, tok: 0},
};

function restoreOrg() {      // avtomatik tanlangan tashkilotni foydalanuvchining oddiy tanloviga qaytaradi
  if (S.orgAuto && S.orgSaved) S.orgId = S.orgSaved;
  S.orgAuto = false;
}
const normName = s => String(s || "").toLowerCase().replace(/ё/g, "е").replace(/\s+/g, " ").trim();
function applyOrgRule() {     // zakaz: kontragentga qarab tashkilot (aeroport -> HASANOV GOODS, qolgani -> UNIGEL BIZNES)
  const r = S.boot && S.boot.order_rule;
  if (S.dir !== "customerorder" || !S.cp || !r) return;
  const id = r.airports.includes(normName(S.cp.name)) ? r.airport_org_id : r.other_org_id;
  if (id && S.boot.organizations.some(o => o.id === id)) {
    if (!S.orgAuto) S.orgSaved = S.orgId;
    S.orgId = id; S.orgAuto = true;
  }
}
function newOrder(cp) {       // «Zakaz» bo'limidagi / mijoz sahifasidagi «Yangi zakaz» tugmasi
  S.dir = "customerorder";
  restoreOrg();
  Object.assign(S, {cp: cp || null, cart: [], comment: "", when: "", rid: uuid(), done: null, sending: false, sobran: false});
  S.tab = "doc"; S.od = null; S.cd = null;
  applyOrgRule(); applyPaymentDefault(); render(); window.scrollTo(0, 0);
}

function resetDoc() {
  restoreOrg();
  Object.assign(S, {cp: null, cart: [], comment: "", when: "", rid: uuid(), done: null, sending: false, sobran: false});
  applyPaymentDefault();
}

function pay() { return S.boot.payments[S.dir] || null; }
function applyPaymentDefault() {
  const p = pay();
  S.payId = p ? (p.default || (p.required ? null : "")) : null;
}
const total = () => S.cart.reduce((s, i) => s + (Number(i.qty) || 0) * (Number(i.price) || 0), 0);

/* ---------- ko'rinish ---------- */
function goTab(key) {
  S.tab = key; S.od = null; S.cd = null; S.fu.open = false; S.mk.open = false; S.vl.open = S.role === "worker" && key === "doc"; S.fromHome = false;
  if (key === "home") loadSummary();
  if (key === "hist") resetHistory();
  if (key === "ord") { if (S.ship.rows) loadShip(true); else resetShip(); resetOrd(); }   // eski ro'yxat darrov ko'rinadi, yangisi fonda keladi
  if (key === "cust") resetCust();
  if (key === "vn") resetVanna();
  render(); window.scrollTo(0, 0);
}

function render() {
  const keep = document.activeElement;
  const focus = keep && keep.dataset && keep.dataset.k;
  const pos = focus ? keep.selectionStart : null;
  const actions = S.role !== "worker" && S.tab === "ord" && S.od && S.od.det && !S.od.editing && !S.od.edit && S.od.det.actions.length ? S.od.det.actions : null;
  const showBar = (S.tab === "doc" && !S.done && !S.fu.open && !S.mk.open && !S.vl.open) || !!actions;
  const view = S.tab + (S.od ? "|od" : "") + (S.cd ? "|cd" : "") + (S.tab === "vn" ? (S.vn.add ? "|add" : S.vn.cafe ? "|" + S.vn.cafe.id : "") : "");
  const entering = S.shown !== view; S.shown = view;     // animatsiya faqat bo'lim almashganda
  const sy = window.scrollY;                          // qayta chizganda sahifa yuqoriga sakramasin
  document.body.classList.toggle("has-bar", showBar);
  const pending = S.ship.sum ? (S.ship.sum.new || 0) + (S.ship.sum.pending || 0) : 0;
  const tab = (key, ico, label, badge) => el("button", {class: "tab" + (S.tab === key ? " on" : ""), onclick: () => goTab(key)},
    /^[a-z]/.test(ico) ? icon(ico) : el("span", {class: "emo"}, ico), el("span", {}, label), badge ? el("i", {class: "nb"}, String(badge)) : null);
  const main = S.tab === "home" ? homeView()
    : S.tab === "doc" ? docView()
    : S.tab === "ord" ? (S.od ? odView() : ordView())
    : S.tab === "cust" ? (S.cd ? cdView() : custView())
    : S.tab === "stock" ? stockView()
    : S.tab === "vn" ? vannaView()
    : S.tab === "ab" ? abarotView() : historyView();
  $app.replaceChildren(...[
    el("header", {class: "hdr"},
      el("div", {class: "brand"}, el("span", {class: "wm"}, "CONO")),
      el("div", {class: "hr"},
        // ikonka ostida yozuv: ishchilar nima qilishini o'qib biladi. Tun/Kun — bosilganda nima bo'lishini ko'rsatadi
        el("button", {class: "themebtn themetog", "aria-label": document.documentElement.dataset.theme === "dark" ? "Yorug' (kunduzgi) ko'rinish" : "Qorong'i (tungi) ko'rinish", onclick: toggleTheme},
          icon(document.documentElement.dataset.theme === "dark" ? "sun" : "moon"), el("span", {}, document.documentElement.dataset.theme === "dark" ? "Kun" : "Tun")))),
    el("main", {class: entering ? "enter" : ""}, main),
    showBar ? (actions ? actionBar(actions) : submitBar()) : null,
    el("nav", {class: "nav" + (S.role === "worker" || S.role === "sklad" ? " few" : "")},     // 2-3 bo'lim: kattaroq ikonka va yozuv
      ...(S.role === "worker" ? [tab("doc", "truck", "Viloyat"), tab("ord", "out", "Otgruzka"), tab("vn", "vanna", "Vanna")] :
        S.role === "sklad" ? [tab("stock", "count", "Sanash"), tab("ab", "turn", "Abarot")] :
        // ish tartibi bo'yicha: Bosh (kun holati) → kelgan zakazlar → hujjat yozish → ombor → vanna → mijozlar; Tarix — Bosh sahifada
        [tab("home", "home", "Bosh"), tab("ord", "cart", "Zakaz", pending), tab("doc", "doc", "Hujjat"),
         tab("stock", "stock", "Qoldiq"), tab("vn", "vanna", "Vanna"), tab("cust", "cust", "Mijoz")]))
  ].filter(Boolean));
  if (!entering && sy > 0) window.scrollTo(0, sy);
  if (focus) {
    const n = $app.querySelector(`[data-k="${focus}"]`);
    if (n) { n.focus(); try { n.setSelectionRange(pos, pos); } catch (_) {} }
  }
  $app.querySelectorAll(".seg .on").forEach(n => {      // faqat gorizontal — sahifani sakratmaydi
    const c = n.parentElement; if (c && c.scrollWidth > c.clientWidth) c.scrollLeft = n.offsetLeft - (c.clientWidth - n.offsetWidth) / 2;
  });
  tgSync(showBar && !actions);
}

/* ---------- Telegram'ning o'z tugmalari: «Orqaga» (tepada) va asosiy tugma (pastda) ----------
   Eski Telegram yoki oddiy brauzerda jim o'tadi — ilovadagi o'z tugmalari baribir ishlaydi. */
const tgAtLeast = v => !!(tg && tg.isVersionAtLeast && tg.isVersionAtLeast(v) && tg.platform !== "unknown");
function backAction() {          // hozirgi ko'rinishdan bir qadam orqaga qaytish (yo'q bo'lsa — null)
  if (S.od) return closeOrder;
  if (S.cd) return () => { S.cd = null; render(); };
  if (S.tab === "vn" && S.vn.add) return () => { S.vn.add = null; render(); };
  if (S.tab === "vn" && S.vn.cafe) return vnClose;
  const home = () => { if (S.fromHome) { S.fromHome = false; S.tab = "home"; loadSummary(); } render(); window.scrollTo(0, 0); };
  if (S.fu && S.fu.open) return () => { S.fu.open = false; home(); };
  if (S.mk && S.mk.open) return () => { S.mk.open = false; S.mk.edit = null; home(); };
  if (S.vl && S.vl.open && S.role !== "worker") return () => { S.vl.open = false; home(); };
  if (S.fromHome && S.tab === "ord" && (S.zv === "std" || S.zv === "cm")) return () => { S.zv = "ship"; home(); };
  return null;
}
function tgSync(submitShown) {
  if (!tgAtLeast("6.1")) return;
  try {
    backAction() ? tg.BackButton.show() : tg.BackButton.hide();
    const mb = tg.MainButton, on = !!(submitShown && S.cart.length);
    if (on) {
      const color = getComputedStyle(document.documentElement).getPropertyValue("--coral").trim();
      mb.setParams(Object.assign({text: S.dir === "customerorder" ? "Zakazni yaratish ✓" : "Yaratish ✓", is_active: !S.sending, is_visible: true},
        /^#[0-9a-f]{6}$/i.test(color) ? {color, text_color: "#FFFFFF"} : {}));
      if (S.sending) mb.showProgress(false); else mb.hideProgress();
    } else { mb.hideProgress(); mb.hide(); }
    document.body.classList.toggle("tg-main", on);
    if (tgAtLeast("6.2")) {      // savatda mahsulot bor va hujjat hali yaratilmagan — tasodifan yopib yubormaslik uchun so'raydi
      if (!S.done && S.cart.length) tg.enableClosingConfirmation(); else tg.disableClosingConfirmation();
    }
  } catch (_) { /* Telegram tugmasi ishlamasa — ilovadagi tugmalar qoladi */ }
}
if (tgAtLeast("6.1")) {
  tg.BackButton.onClick(() => { const f = backAction(); if (f) { try { tg.HapticFeedback.impactOccurred("light"); } catch (_) {} f(); } });
  tg.MainButton.onClick(() => { if (!S.sending) submit(); });
}

/* ---------- rang mavzusi (yorug' / qorong'i) ---------- */
const THEME_BG = {light: "#F6F3FF", dark: "#12111C"};
function applyTheme(name) {
  name = name === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = name;
  try { localStorage.setItem("theme", name); } catch (_) { /* saqlab bo'lmasa — jim */ }
  if (tgAtLeast("6.9")) { try { tg.CloudStorage.setItem("theme", name); } catch (_) {} }   // telefon va kompyuterda bir xil
  // sahifa foni tanlangan mavzudan (--cream) — Telegram oynasi ham shu rangda bo'ladi
  const color = getComputedStyle(document.documentElement).getPropertyValue("--cream").trim() || THEME_BG[name];
  const m = document.querySelector('meta[name="theme-color"]'); if (m) m.setAttribute("content", color);
  if (tg) for (const fn of ["setHeaderColor", "setBackgroundColor", "setBottomBarColor"]) { try { if (tg[fn]) tg[fn](color); } catch (_) {} }
}
function toggleTheme() { applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"); if (typeof render === "function" && S.boot) render(); }
// 🎨 tugmasi: navbatdagi mavzuga o'tish (keyingi ochilishda yana tasodifiy tanlanadi)
function nextSkin() {
  const keys = Object.keys(SKINS), i = keys.indexOf(document.documentElement.dataset.skin);
  setSkin(keys[(i + 1) % keys.length]);
  applyTheme(document.documentElement.dataset.theme);
  toast("🎨 Rang: " + SKINS[document.documentElement.dataset.skin][0], true);
  if (typeof render === "function" && S.boot) render();
}
try {
  const saved = localStorage.getItem("theme");
  applyTheme(saved === "dark" || saved === "light" ? saved : (tg && tg.colorScheme === "dark") ? "dark" : "light");
  if (!saved && tgAtLeast("6.9")) {       // bu qurilmada tanlov yo'q — boshqa qurilmada tanlangani Telegram bulutidan olinadi
    tg.CloudStorage.getItem("theme", (err, v) => {
      if (!err && (v === "dark" || v === "light") && v !== document.documentElement.dataset.theme) {
        applyTheme(v); if (typeof render === "function" && S.boot) render();
      }
    });
  }
} catch (_) { applyTheme("light"); }

/* ---------- ochiladigan ro'yxatlar: brauzerning oddiy ro'yxati o'rniga pastdan chiqadigan varaq ----------
   Hamma <select> uchun ishlaydi: bosilganda varaq ochiladi, tanlangani select'ga yoziladi va "change" yuboriladi. */
function openSheet(sel) {
  const old = document.querySelector(".dd-wrap"); if (old) old.remove();
  const empty = [...sel.options].find(o => o.value === "");
  const lab = sel.closest(".fld") && sel.closest(".fld").querySelector(":scope > span");
  const title = lab ? lab.textContent.trim() : empty ? empty.textContent.replace(/\.+$/, "") : "Tanlang";
  const wrap = el("div", {class: "dd-wrap"});
  const close = () => { wrap.classList.add("out"); setTimeout(() => wrap.remove(), 180); };
  const chk = el("span", {class: "ok"}); chk.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5 9-10"/></svg>';
  wrap.append(el("div", {class: "dd-bg", onclick: close}),
    el("div", {class: "dd", role: "listbox", "aria-label": title},
      el("div", {class: "grab"}), el("h4", {}, title),
      el("div", {class: "dd-list"}, [...sel.options].filter(o => o.value !== "" && !o.disabled).map(o => {
        const on = o.value === sel.value;
        return el("button", {class: on ? "on" : "", role: "option", "aria-selected": on ? "true" : "false", onclick: () => {
          close();
          if (sel.value !== o.value) { sel.value = o.value; sel.dispatchEvent(new Event("change", {bubbles: true})); }
        }}, el("span", {}, o.textContent), on ? chk.cloneNode(true) : null);
      }))));
  document.body.append(wrap);
  const cur = wrap.querySelector(".dd-list .on"); if (cur) cur.scrollIntoView({block: "nearest"});
}
(() => {
  const pick = t => { const s = t && t.closest && t.closest("select"); return s && !s.disabled && !s.multiple ? s : null; };
  let moved = false;
  document.addEventListener("touchstart", () => { moved = false; }, {capture: true, passive: true});
  document.addEventListener("touchmove", () => { moved = true; }, {capture: true, passive: true});
  document.addEventListener("touchend", e => { const s = pick(e.target); if (!s || moved) return; e.preventDefault(); s.blur(); openSheet(s); }, true);
  document.addEventListener("mousedown", e => { const s = pick(e.target); if (!s || e.button) return; e.preventDefault(); s.blur(); openSheet(s); }, true);
  document.addEventListener("keydown", e => { if (e.key === "Escape") { const w = document.querySelector(".dd-wrap"); if (w) w.remove(); } });
})();

function select(options, value, onchange, placeholder) {
  const s = el("select", {onchange: e => onchange(e.target.value)},
    placeholder ? el("option", {value: ""}, placeholder) : null,
    options.map(o => el("option", {value: o.id}, o.name)));
  s.value = value || "";
  return s;
}

/* ---------- Bosh sahifa: kun holati va ishlar kun tartibida ----------
   Ertalab: kelgan zakazlarni ko'rish → Feed Up / Makro / viloyatdan kelganini kiritish → qo'lda hujjat → ombor va hisob. */
const UZ_MON = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"];
const UZ_DAY = ["yakshanba", "dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba"];
function tkToday() {           // Toshkent sanasi (qurilma vaqt zonasidan qat'i nazar)
  const d = new Date(Date.now() + (300 + new Date().getTimezoneOffset()) * 60000);
  return d.getDate() + " " + UZ_MON[d.getMonth()] + ", " + UZ_DAY[d.getDay()];
}
let sumBusy = false;
function loadSummary() {
  if (S.role !== "admin" || sumBusy) return;
  sumBusy = true;
  api("/api/summary").then(sum => { S.ship.sum = sum; if (S.tab === "home" || S.tab === "ord") render(); }).catch(() => {}).finally(() => { sumBusy = false; });
}
function fmtMln(v) {           // 15 120 000 -> "15,1 mln"
  if (!v) return "0";
  return v >= 1e6 ? (Math.round(v / 1e5) / 10).toString().replace(".", ",") + " mln" : fmt(Math.round(v));
}
function fmtShort(v) {         // KPI uchun: [son, birlik] — 15 120 000 -> ["15,1", "mln so'm"]
  v = Number(v) || 0;
  if (v >= 1e6) return [(Math.round(v / 1e5) / 10).toString().replace(".", ","), "mln so'm"];
  if (v >= 1e3) return [String(Math.round(v / 1e3)), "ming so'm"];
  return [String(Math.round(v)), "so'm"];
}
function hmRow(ico, title, sub, onclick, count) {
  return el("button", {class: "hm-row", onclick},
    el("span", {class: "hi"}, icon(ico)),
    el("span", {class: "tx"}, el("b", {}, title), sub ? el("small", {}, sub) : null),
    count != null ? el("span", {class: "ct"}, String(count)) : null,
    el("span", {class: "cv"}, icon("chev")));
}
function hmOpen(fn) { return () => { S.od = null; S.cd = null; S.fu.open = false; S.mk.open = false; S.vl.open = false; fn(); S.fromHome = true; render(); window.scrollTo(0, 0); }; }
function homeView() {
  const s = S.ship.sum || {}, has = !!S.ship.sum;
  const n = (v) => has ? String(v || 0) : "–";
  const toOrd = (zv) => () => { goTab("ord"); S.zv = zv; render(); };
  const newDoc = (k) => () => {
    goTab("doc"); S.dir = k; if (k === "loss") S.cp = null;
    if (k === "customerorder") applyOrgRule(); else restoreOrg();
    applyPaymentDefault(); render();
  };
  const kpi = (v, t, on, hot) => el("button", {class: "k" + (hot ? " hot" : ""), onclick: on}, el("b", {}, v), el("span", {}, t));
  return [
    el("div", {class: "hm-head"},
      el("div", {class: "hm-date"}, tkToday()),
      el("h1", {class: "hm-title"}, "Bugungi", el("br"), el("span", {}, "ish"))),
    el("div", {class: "hm-kpi"},
      kpi(n(s.new), "yangi zakaz", toOrd("ship"), has && s.new > 0),
      kpi(n(s.pending), "otgruzkaga tayyor", toOrd("ship")),
      kpi(has ? fmtShort(s.today_sum)[0] : "–", (has ? fmtShort(s.today_sum)[1] + " " : "") + "bugun otgruzildi", toOrd("dem"))),
    el("section", {class: "hm-sec"}, el("h2", {}, "Zakazlar", el("small", {}, "1")),
      hmRow("cart", "Kelgan zakazlar", has ? (s.new || 0) + " ta yangi, " + (s.pending || 0) + " ta otgruzkaga tayyor" : "Yangi va tayyor zakazlar", toOrd("ship"), has ? (s.new || 0) + (s.pending || 0) : null),
      hmRow("out", "Otgruzkalar", has ? "Bugun " + (s.today_count || 0) + " ta · " + fmtMln(s.today_sum) + " so'm" : "Bugungi otgruzkalar", toOrd("dem"))),
    el("section", {class: "hm-sec"}, el("h2", {}, "Kiritish", el("small", {}, "2")),
      hmRow("bolt", "Feed Up zakaz", "Matndan tezkor zakaz", hmOpen(() => { S.tab = "doc"; S.fu.open = true; applyOrgRule(); })),
      hmRow("bag", "Makro", "Excel zakaz, filiallar va mahsulotlar", hmOpen(() => { S.tab = "doc"; S.mk.open = true; S.mk.data = null; S.mk.err = null; S.mk.res = null; })),
      hmRow("truck", "Viloyat nakladnoylari", "Viloyatga yuk xati", hmOpen(() => { S.tab = "ord"; S.zv = "vl"; S.vl.open = true; applyOrgRule(); if (S.vl.list === null) vlLoad(); }))),
    el("section", {class: "hm-sec"}, el("h2", {}, "Yangi hujjat", el("small", {}, "3")),
      hmRow("ord", "Zakaz", "Mijoz buyurtmasi", newDoc("customerorder")),
      hmRow("out", "Chiqim", "Mijozga otgruzka", newDoc("demand")),
      hmRow("in", "Kirim", "Postavshikdan", newDoc("supply")),
      hmRow("trash", "Списание", "Hisobdan chiqarish", newDoc("loss"))),
    el("section", {class: "hm-sec"}, el("h2", {}, "Ombor va hisob", el("small", {}, "4")),
      hmRow("stock", "Qoldiq", "Ombordagi mahsulotlar, sanash", () => goTab("stock")),
      hmRow("vanna", "Vanna", "Kafelardagi vannalar", () => goTab("vn")),
      hmRow("cust", "Mijozlar", "Savdo va qarzlar", () => goTab("cust")),
      hmRow("hist", "Tarix", "Yaratilgan hujjatlar", () => goTab("hist")),
      hmRow("ruler", "Standartlar", "Mahsulot standartlari", hmOpen(() => { S.tab = "ord"; S.zv = "std"; S.std.sel = null; })),
      hmRow("chat", "Izoh tekshiruvi", "Zakaz izohlaridagi mahsulotlar", hmOpen(() => { S.tab = "ord"; S.zv = "cm"; })))
  ];
}

function docView() {
  if (S.done) {
    return el("div", {class: "card done"},
      el("div", {class: "confetti", "aria-hidden": "true"}, Array.from({length: 10}, () => el("i"))),
      el("div", {class: "big"}, "✓"),
      el("h2", {}, S.done.direction === "customerorder" ? "Zakaz yaratildi" : "Hujjat yaratildi"),
      el("div", {class: "hint"}, `${DIRS[S.done.direction]} · № ${S.done.name}` + (S.done.sobran ? " · Собран" : "")),
      S.done.direction === "customerorder" && S.done.id ? el("button", {onclick: () => openOrder(S.done.id)}, "🧾 Zakazni ochish") : null,
      NAK_TYPES.includes(S.done.direction) && S.done.id ? docInvoiceBtns(S.done.direction, S.done.id) : null,
      el("button", {class: S.done.direction === "customerorder" ? "ghost" : "",
        onclick: () => { const ord = S.done.direction === "customerorder"; resetDoc(); if (ord) S.dir = "customerorder"; applyPaymentDefault(); render(); }},
        S.done.direction === "customerorder" ? "➕ Yana zakaz" : "➕ Yangi hujjat"));
  }
  if (S.fu.open) return feedView();
  if (S.mk.open) return makroView();
  if (S.vl.open) return vilView();
  const p = pay();
  return [
    el("h1", {class: "pg-title"}, S.dir === "customerorder" ? "Yangi zakaz" : "Yangi hujjat"),
    el("div", {class: "seg2", role: "tablist"}, Object.entries(DIR_META).map(([k, m]) =>
      el("button", {class: S.dir === k ? "on" : "", role: "tab", "aria-selected": String(S.dir === k), onclick: () => {
        S.dir = k; if (k === "loss") S.cp = null;
        if (k === "customerorder") applyOrgRule(); else restoreOrg();
        applyPaymentDefault(); render();
      }}, m.title))),
    el("div", {class: "card setl", id: "settings"},
      el("div", {class: "fld"}, el("span", {}, lbl("org", "Tashkilot")), select(S.boot.organizations, S.orgId, v => { S.orgId = v; S.orgAuto = false; saveDefaults(); }, "Tanlang...")),
      S.dir === "customerorder" && S.orgAuto ? el("div", {class: "hint", style: "padding-bottom:8px"}, "✨ Tashkilot kontragentga qarab avtomatik tanlandi") : null,
      el("div", {class: "fld"}, el("span", {}, lbl("store", "Ombor")), select(S.boot.stores, S.storeId, v => { S.storeId = v; saveDefaults(); }, "Tanlang...")),
      p ? el("div", {class: "fld"}, el("span", {}, lbl("card", "Тип оплаты" + (p.required ? " *" : ""))),
            select(p.options, S.payId, v => { S.payId = v; }, p.required ? "Tanlang..." : "— yo'q —")) : null,
      el("div", {class: "fld"}, el("span", {}, lbl("clock", "Sana va soat")),
        el("input", {"data-k": "when", type: "datetime-local", value: S.when || nowLocal(), oninput: e => { S.when = e.target.value; }}))),
    S.dir !== "loss" ? counterpartyCard() : null,
    productsCard(),
    el("div", {class: "card"},
      el("label", {style: "margin-top:0"}, lbl("note", "Izoh")),
      el("textarea", {"data-k": "comment", placeholder: "Ixtiyoriy", value: S.comment,
        oninput: e => { S.comment = e.target.value; }}),
      S.dir === "customerorder" ? el("label", {class: "sw"},
        el("input", {type: "checkbox", checked: S.sobran, onchange: e => { S.sobran = e.target.checked; }}),
        el("span", {}, "Darhol «Собран» qilish (otgruzkaga tayyor)")) : null)
  ];
}

/* --- kontragent --- */
let cpResults = null;
const cpSearch = debounce(async q => {
  if (q.trim().length < 2) { cpResults = null; return render(); }
  try { cpResults = {q, rows: await api("/api/counterparties?q=" + encodeURIComponent(q.trim()))}; }
  catch (e) { toast(e.message); cpResults = null; }
  render();
});
let cpQuery = "";

// Oxirgi tanlangan kontragentlar (shu qurilmada eslab qolinadi) — bir bosishda tanlanadi
function recentCps() { try { return JSON.parse(localStorage.getItem("recent_cp") || "[]"); } catch (e) { return []; } }
function rememberCp(cp) {
  try {
    const l = recentCps().filter(x => x.id !== cp.id);
    l.unshift({id: cp.id, name: cp.name});
    localStorage.setItem("recent_cp", JSON.stringify(l.slice(0, 10)));
  } catch (e) { /* xotira yopiq bo'lsa ham ilova ishlayveradi */ }
}
// Oxirgi mijozlar avatarlari — tanlangan mavzu ranglaridan (matn rangi --navy, kontrast saqlanadi)
const AV_COLORS = ["color-mix(in srgb,var(--coral) 32%,#fff)", "color-mix(in srgb,var(--vio) 22%,#fff)", "color-mix(in srgb,var(--navy) 12%,#fff)",
  "color-mix(in srgb,var(--coral) 18%,#fff)", "color-mix(in srgb,var(--vio) 12%,#fff)"];
function recentStories() {
  const l = recentCps();
  if (!l.length) return null;
  return el("div", {class: "stories"}, l.map((c, i) => el("button", {class: "st", onclick: () => { S.cp = c; cpResults = null; rememberCp(c); applyOrgRule(); render(); }},
    el("div", {class: "av", style: "background:" + AV_COLORS[i % AV_COLORS.length]}, (c.name.match(/[\p{L}\p{N}]/gu) || ["?"]).slice(0, 2).join("").toUpperCase()),
    el("span", {}, c.name))));
}

function counterpartyCard() {
  if (S.cp) {
    const ini = (S.cp.name.match(/[\p{L}\p{N}]/gu) || ["?"]).slice(0, 2).join("").toUpperCase();
    return el("div", {class: "card cpbar"}, el("div", {class: "ci"}, ini),
      el("div", {class: "nm"}, el("small", {}, "KONTRAGENT"), el("b", {}, S.cp.name)),
      el("button", {"aria-label": "Kontragentni almashtirish", onclick: () => { S.cp = null; cpResults = null; cpQuery = ""; restoreOrg(); render(); }}, "✎"));
  }
  const q = cpQuery.trim();
  const exact = cpResults && cpResults.rows.some(r => r.name.trim().toLowerCase() === q.toLowerCase());
  return el("div", {class: "card"}, el("h3", {}, lbl("user", "Kontragent")),
    el("input", {"data-k": "cp", type: "search", placeholder: "Nomi bo'yicha qidiring...", value: cpQuery,
      oninput: e => { cpQuery = e.target.value; cpSearch(cpQuery); }}),
    !q ? recentStories() : null,
    cpResults && cpResults.q === q ? el("div", {class: "list"},
      cpResults.rows.map(r => el("div", {class: "row", onclick: () => { S.cp = r; cpResults = null; rememberCp(r); applyOrgRule(); render(); }},
        el("div", {class: "grow name"}, r.name))),
      !exact ? el("div", {class: "row create", onclick: () => createCp(q)}, `➕ «${q}» ni yaratish`) : null) : null);
}

async function createCp(name) {
  try { S.cp = await api("/api/counterparties", {method: "POST", body: {name}}); rememberCp(S.cp); cpResults = null; applyOrgRule(); toast("Kontragent yaratildi", true); }
  catch (e) { toast(e.message); }
  render();
}

/* --- mahsulotlar --- */
let prodResults = null, prodQuery = "";
const prodSearch = debounce(async q => {
  if (q.trim().length < 2) { prodResults = null; return render(); }
  try { prodResults = {q: q.trim(), rows: await api("/api/products?q=" + encodeURIComponent(q.trim()))}; }
  catch (e) { toast(e.message); prodResults = null; }
  render();
});

function addProduct(p) {
  const ex = S.cart.find(i => i.id === p.id);
  if (ex) ex.qty = (Number(ex.qty) || 0) + 1;
  else S.cart.push({id: p.id, name: p.name, qty: 1, price: p.price || 0, image: !!p.image});
  prodResults = null; prodQuery = "";
  if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred("light");
  render();
}

function productsCard() {
  const q = prodQuery.trim();
  return el("div", {class: "card"}, el("h3", {}, "🛒 Mahsulotlar"),
    el("input", {"data-k": "prod", type: "search", placeholder: "Nom yoki artikul bo'yicha qidiring...", value: prodQuery,
      oninput: e => { prodQuery = e.target.value; prodSearch(prodQuery); }}),
    prodResults && prodResults.q === q ? (prodResults.rows.length ?
      el("div", {class: "list rail"}, prodResults.rows.map(p => el("div", {class: "row pcard", onclick: () => addProduct(p)},
        pimg(p.name, p.id, p.image), el("div", {class: "pname"}, p.name), p.article ? el("div", {class: "sub"}, p.article) : null,
        el("div", {class: "pprice"}, p.price ? [fmt(p.price), el("small", {}, " so'm")] : "—"),
        el("div", {class: "plus"}, "+")))) :
      el("div", {class: "list"}, el("div", {class: "empty"}, "Hech narsa topilmadi"))) : null,
    S.cart.length ? el("div", {style: "margin-top:12px"},
      S.cart.map(cartRow),
      el("div", {class: "total"}, el("span", {}, "Jami"), el("span", {id: "total"}, fmt(total()) + " so'm"))) :
      el("div", {class: "empty"}, "Mahsulot qo'shilmagan"));
}

function cartRow(it, idx) {
  const sum = el("div", {class: "sum"}, fmt((Number(it.qty) || 0) * (Number(it.price) || 0)));
  const refresh = () => { sum.textContent = fmt((Number(it.qty) || 0) * (Number(it.price) || 0)); document.getElementById("total").textContent = fmt(total()) + " so'm"; const bt = document.getElementById("bartotal"); if (bt) bt.textContent = fmt(total()) + " so'm"; };
  const qty = el("input", {type: "number", inputmode: "decimal", min: "0", step: "any", value: it.qty,
    "aria-label": "Miqdor", oninput: e => { it.qty = e.target.value; refresh(); }});
  const step = d => () => { it.qty = Math.max(0, Math.round(((Number(it.qty) || 0) + d) * 1000) / 1000); qty.value = it.qty; refresh(); };
  return el("div", {class: "item"},
    el("div", {class: "top"}, el("div", {class: "nm nmw"}, pimg(it.name, it.id, it.image, true), el("span", {}, it.name)),
      el("button", {class: "del", "aria-label": "O'chirish", onclick: () => { S.cart.splice(idx, 1); render(); }}, "×")),
    el("div", {class: "ctl"},
      el("div", {class: "stepper"}, el("button", {onclick: step(-1), "aria-label": "Kamaytirish"}, "−"), qty, el("button", {onclick: step(1), "aria-label": "Ko'paytirish"}, "+")),
      el("div", {class: "price"}, el("input", {type: "number", inputmode: "decimal", min: "0", step: "any", value: it.price,
        placeholder: "Narx", "aria-label": "Narx", oninput: e => { it.price = e.target.value; refresh(); }})),
      sum));
}

/* --- yuborish --- */
function submitBar() {
  return el("div", {class: "bar"}, el("div", {class: "dock"},
    el("div", {class: "sm"}, el("small", {}, S.cart.length + " ta mahsulot"), el("b", {id: "bartotal"}, fmt(total()) + " so'm")),
    el("button", {id: "submit", disabled: S.sending, onclick: submit},
      S.sending ? "Yaratilmoqda..." : (S.dir === "customerorder" ? "Zakazni yaratish ✓" : "Yaratish ✓"))));
}

