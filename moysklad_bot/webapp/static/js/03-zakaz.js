/* 03-zakaz.js — Zakaz ro'yxatlari: jo'natish kutayotganlar, buyurtmalar, otgruzkalar, abarot; Standartlar.
   Mini App bir nechta oddiy <script> fayliga bo'lingan: hammasi index.html dagi tartibda yuklanadi va umumiy o'zgaruvchilarni (S, tg, el, render...) bo'lishadi. */
"use strict";
/* ---------- Zakaz: jo'natish kutayotganlar («Собран») va hamma buyurtmalar ---------- */
const spinner = text => el("div", {class: "center"}, el("div", {class: "spin"}), text || "Yuklanmoqda...");
const shortSum = n => n >= 1e6 ? (n / 1e6).toFixed(1).replace(".0", "") + " mln" : n >= 1e3 ? Math.round(n / 1e3) + " ming" : String(Math.round(n));

function resetShip() { Object.assign(S.ship, {rows: null, loading: false, err: null, tok: S.ship.tok + 1}); }
function resetOrd() { Object.assign(S.ord, {rows: null, loading: false, err: null, tok: S.ord.tok + 1}); }

function orderRow(o, showState) {
  return el("div", {class: "row", onclick: () => openOrder(o.id)},
    el("div", {class: "grow"},
      el("div", {class: "name"}, "№ " + o.name,
        showState && o.state ? el("span", {class: "tag"}, o.state) : null,
        o.airport ? el("span", {class: "tag"}, "HASANOV") : null,
        o.has_demand ? el("span", {class: "tag"}, "otgruzka bor") : null,
        o.comment ? el("span", {class: "tag"}, "📝 izoh") : null),
      el("div", {class: "sub"}, [o.agent, fmtMoment(o.moment)].filter(Boolean).join(" · "))),
    el("div", {class: "end"}, o.sum ? fmt(o.sum) : ""));
}

const _ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
function _daysAgo(n) { const d = new Date(); d.setDate(d.getDate() - n); return _ymd(d); }
function isPeriod(D, a, b) { return a === "" ? (!D.from && !D.to) : (D.from === _daysAgo(a) && D.to === _daysAgo(b)); }
function setPeriod(D, a, b) { D.from = a === "" ? "" : _daysAgo(a); D.to = a === "" ? "" : _daysAgo(b); resetDem(); render(); }

// Qidirilgan kontragent/davr bo'yicha qisqa xulosa: nechta otgruzka, jami va eng oxirgi sana
function demSummary(D) {
  if (!D.rows || !D.rows.length || !(D.q.trim() || D.from || D.to)) return null;
  const sum = D.rows.reduce((s, r) => s + (r.sum || 0), 0);
  return el("div", {class: "card", style: "background:var(--navy);color:var(--on-navy)"},
    el("div", {style: "font-weight:800"}, `📤 ${D.rows.length} ta otgruzka · ${fmt(sum)} so'm`),
    el("div", {class: "hint", style: "color:inherit;opacity:.8;margin-top:4px"}, "Eng oxirgisi: " + fmtMoment(D.rows[0].moment)));
}
// Otgruzkalar kun bo'yicha guruhlanadi: «26.11.2026 · 3 ta · 4 500 000»
const _num = (r) => { const m = String(r.name || "").match(/\d+/); return m ? parseInt(m[0], 10) : 0; };
function demandGroups(rows) {      // kun bo'yicha guruhlanadi, kun ichida — nakladnoy RAQAMI bo'yicha (kattasi birinchi), soat bo'yicha emas
  const out = []; let cur = null;
  rows.forEach(r => {
    const day = (fmtMoment(r.moment) || "").split(" ")[0];
    if (!cur || cur.day !== day) { cur = {day, items: []}; out.push(cur); }
    cur.items.push(r);
  });
  out.forEach(g => g.items.sort((a, b) => _num(b) - _num(a) || String(b.moment).localeCompare(String(a.moment))));
  return out.map(g => el("div", {},
    el("div", {class: "hint", style: "font-weight:800;margin:10px 4px 4px"},
      `📅 ${g.day} · ${g.items.length} ta · ${fmt(g.items.reduce((s, x) => s + (x.sum || 0), 0))}`),
    el("div", {class: "list"}, g.items.map(demandRow))));
}

function listBody(H, rowFn, emptyText, retry, groupFn) {
  if (H.rows === null || (H.loading && !H.rows)) return spinner();
  if (H.err) return el("div", {class: "err"}, "⚠️ " + H.err, el("button", {class: "more", onclick: retry}, "Qayta urinish"));
  if (!H.rows.length) return el("div", {class: "empty"}, emptyText);
  if (groupFn) return el("div", {}, groupFn(H.rows));
  return el("div", {class: "list"}, H.rows.map(rowFn));
}

async function loadShip(silent) {
  const H = S.ship, my = ++H.tok;
  H.loading = true; H.err = null; if (!silent) render();
  try {
    const a = await api("/api/ship-orders");
    if (my !== H.tok) return;
    H.rows = a.orders; H.fresh = a.new || []; if (a.summary) H.sum = a.summary;
    Cache.set("ship", {rows: H.rows, fresh: H.fresh, sum: H.sum});
  } catch (e) {
    if (my !== H.tok) return;
    if (!silent) H.err = e.message;
    if (!H.rows) H.rows = [];
  }
  H.loading = false; render();
}
// «Zakaz → Yangi» ochiq tursa, yangi zakazlar o'zi paydo bo'ladi (har 30 soniyada jim yangilanadi)
setInterval(() => {
  if (S.tab === "ord" && S.zv === "ship" && !S.od && !document.hidden && !S.ship.loading) loadShip(true);
}, 30000);

async function loadOrders() {
  const H = S.ord, my = ++H.tok;
  H.loading = true; H.err = null; render();
  try {
    const d = await api("/api/orders?" + new URLSearchParams({state: H.state, q: H.q.trim()}));
    if (my !== H.tok) return;
    H.rows = d.orders; H.states = d.states;
    if (H.state === "all" && !H.q.trim()) Cache.set("ord", {rows: H.rows, states: H.states});
  } catch (e) {
    if (my !== H.tok) return;
    H.err = e.message; if (!H.rows) H.rows = [];
  }
  H.loading = false; render();
}
const ordSearch = debounce(() => { resetOrd(); render(); }, 450);

// ---------- «Abarot»: «свои» filiallari kun bo'yicha nima va qancha olgani ----------
async function loadAbarot(silent) {
  const A = S.ab, my = ++A.tok;
  A.loading = true; A.err = null; A.stale = false; if (!silent) render();
  try {
    const d = await api("/api/abarot" + (A.date ? "?date=" + A.date : ""));
    if (my !== A.tok) return;
    A.data = d; if (!A.date) A.date = d.date;
  } catch (e) {
    if (my !== A.tok) return;
    A.err = e.message;
  }
  A.loading = false; render();
}
function abShift(n) {
  const A = S.ab, d = new Date((A.date || _ymd(new Date())) + "T12:00:00"); d.setDate(d.getDate() + n);
  A.date = _ymd(d); A.data = null; A.open = null; loadAbarot();
}
const qtyStr = (q, u) => (Math.round(q * 1000) / 1000).toLocaleString("ru-RU") + (u ? " " + u : "");
function abOrderChips(orders) {
  if (S.role === "sklad") return null;           // skladchi zakazni (narxlar bilan) ochmaydi
  return el("div", {style: "display:flex;gap:6px;flex-wrap:wrap;margin-top:6px"}, orders.map(o =>
    el("button", {class: "more", style: "margin:0;padding:6px 10px;width:auto;font-size:12px", onclick: ev => { ev.stopPropagation(); openOrder(o.id); }},
      "🧾 №" + o.name + (o.qty != null ? " · " + qtyStr(o.qty) : ""))));
}
function abarotView() {
  const A = S.ab;
  if ((A.data === null || A.stale) && !A.loading) setTimeout(() => loadAbarot(A.data !== null), 0);
  const dd = A.data;
  const bar = el("div", {class: "card"},
    el("input", {"data-k": "abdate", type: "date", value: A.date, style: "width:100%;box-sizing:border-box", "aria-label": "Kun", onchange: e => { A.date = e.target.value; A.data = null; A.open = null; loadAbarot(); }}),
    el("div", {style: "display:flex;gap:8px;margin-top:8px"},          // strelka yolg'iz emas — yozuvi bilan
      el("button", {class: "more", style: "margin:0;flex:1;padding:11px 8px", onclick: () => abShift(-1)}, "‹ Oldingi kun"),
      el("button", {class: "more", style: "margin:0;flex:1;padding:11px 8px", onclick: () => abShift(1)}, "Keyingi kun ›")),
    el("div", {class: "hint", style: "margin-top:8px"}, "Kun: oldingi kun 19:00 dan shu kun 19:00 gacha tushgan zakazlar"),
    el("div", {class: "seg two", style: "margin-top:10px"},
      [["p", "Mahsulot bo'yicha"], ["b", "Filial bo'yicha"]].map(([k, t]) =>
        el("button", {class: A.view === k ? "on" : "", onclick: () => { A.view = k; A.open = null; render(); }}, t))));
  if (!dd) return [bar, el("div", {class: "card"}, A.err ? el("div", {class: "err"}, "⚠️ " + A.err, el("button", {class: "more", onclick: () => loadAbarot()}, "Qayta urinish")) : spinner())];
  const head = el("div", {class: "card", style: "background:var(--navy);color:var(--on-navy)"},
    el("div", {style: "font-weight:800"}, `🔄 ${dd.products.length} xil mahsulot · ${dd.branches.length} filial · ${dd.orders} zakaz`),
    el("div", {class: "hint", style: "color:inherit;opacity:.8;margin-top:4px"}, `Guruh: «${dd.group}»`));
  if (!dd.orders) return [bar, head, el("div", {class: "card"}, el("div", {class: "empty"}, "Bu kunga «" + dd.group + "» zakazlari yo'q"))];
  if (A.view === "b") {
    const rows = dd.branches.map(b => {
      const key = "b" + b.agent_id, open = A.open === key;
      const items = dd.products.map(p => ({p, q: (p.by.find(x => x.agent_id === b.agent_id) || {}).qty})).filter(x => x.q);
      return el("div", {class: "row", style: "flex-wrap:wrap;cursor:pointer", onclick: () => { A.open = open ? null : key; render(); }},
        el("div", {class: "grow"}, el("div", {class: "name"}, b.agent),
          el("div", {class: "sub"}, `${b.kinds} xil mahsulot · ${b.orders.length} zakaz`)),
        el("div", {class: "end", style: "font-size:13px;white-space:nowrap"}, open ? "▴ Yopish" : "▾ Ochish"),
        open ? el("div", {style: "flex-basis:100%"},
          items.map(x => el("div", {class: "dl2"}, el("span", {}, x.p.name), el("b", {}, qtyStr(x.q, x.p.uom)))),
          abOrderChips(b.orders)) : null);
    });
    return [bar, head, el("div", {class: "card"}, el("div", {class: "list"}, rows))];
  }
  const rows = dd.products.map(p => {
    const open = A.open === p.id;
    return el("div", {class: "row", style: "flex-wrap:wrap;cursor:pointer", onclick: () => { A.open = open ? null : p.id; render(); }},
      pimg(p.name, p.id, p.has_image, true),
      el("div", {class: "grow"}, el("div", {class: "name"}, p.name), el("div", {class: "sub"}, p.by.length + " filial")),
      el("div", {class: "end"}, qtyStr(p.total, p.uom)),
      open ? el("div", {style: "flex-basis:100%"}, p.by.map(b => el("div", {style: "padding:8px 0;border-top:1px solid var(--line)"},
        el("div", {class: "dl2"}, el("span", {}, "🏪 " + b.agent), el("b", {}, qtyStr(b.qty, p.uom))),
        abOrderChips(b.orders)))) : null);
  });
  return [bar, head, el("div", {class: "card"}, el("div", {class: "list"}, rows))];
}

function resetDem() { Object.assign(S.dem, {rows: null, loading: false, err: null, tok: S.dem.tok + 1}); }

async function loadDemands() {
  const H = S.dem, my = ++H.tok;
  H.loading = true; H.err = null; render();
  try {
    const d = await api("/api/demands?" + new URLSearchParams({q: H.q.trim(), from: H.from, to: H.to}));
    if (my !== H.tok) return;
    H.rows = d.demands;
  } catch (e) {
    if (my !== H.tok) return;
    H.err = e.message; if (!H.rows) H.rows = [];
  }
  H.loading = false; render();
}
const demSearch = debounce(() => { resetDem(); render(); }, 450);

// Otgruzka qatori: bosilsa bog'langan zakaz ochiladi (u yerda 🖨 nakladnoy va 📤 PDF tugmalari bor)
function demandRow(d) {
  const open = d.order_id ? () => openOrder(d.order_id) : () => openDoc("demand", d.id);   // MoySklad'da to'g'ridan yozilgan (zakazsiz) otgruzka ham ochiladi
  return el("div", {class: "row", onclick: open},
    el("div", {class: "grow"},
      el("div", {class: "name"}, "№ " + d.name,
        d.order_name ? el("span", {class: "tag"}, "zakaz " + d.order_name) : null,
        d.state ? el("span", {class: "tag"}, d.state) : null,
        d.comment ? el("span", {class: "tag"}, "📝 izoh") : null),
      el("div", {class: "sub"}, d.agent || "")),          // soat ko'rsatilmaydi — tartib raqam bo'yicha, soat chalkashtiradi
    el("div", {class: "end"}, d.sum ? fmt(d.sum) : ""));
}

/* ---------- Standartlar: mahsulot qadamlari (otgruzkada zakaz shu qadamga yaxlitlanadi) ---------- */
const UP_OPTS = [[0.5, "Eng yaqiniga"], [0.4, "Ko'proq yuqoriga"], [0.01, "Doim yuqoriga"], [1, "Doim pastga"]];
async function stdLoad() {
  try { S.std.list = (await api("/api/standards")).standards; S.std.err = null; } catch (e) { S.std.err = e.message; S.std.list = S.std.list || []; }
  render();
}
async function stdCheck() {
  if (S.std.checking) return;
  S.std.checking = true; render();
  try { S.std.chk = Object.fromEntries((await api("/api/standards/check")).items.map(i => [i.name, i])); }
  catch (e) { toast(e.message); }
  S.std.checking = false; render();
}
async function stdRename(old, nu) {
  try { await api("/api/standards/rename", {method: "POST", body: {old, new: nu}}); await stdLoad(); await stdCheck(); toast("Nom to'g'rilandi ✓"); }
  catch (e) { toast(e.message); }
}
const stdFind = debounce(async () => {
  const q = S.std.q.trim(); if (q.length < 2) { S.std.found = []; return render(); }
  try { S.std.found = await api("/api/products?q=" + encodeURIComponent(q)); } catch (_) { S.std.found = []; }
  render();
}, 300);
async function stdSave() {
  const e = S.std.sel; if (!e || S.std.busy) return;
  const step = parseFloat(String(e.step).replace(",", "."));
  if (!(step > 0)) return toast("Qadam 0 dan katta bo'lsin");
  S.std.busy = true; render();
  try {
    await api("/api/standards", {method: "POST", body: {name: e.name, step, min: e.min === "" || e.min == null ? null : parseFloat(String(e.min).replace(",", ".")), up: e.up, unit: e.unit || null}});
    S.std.sel = null; S.std.q = ""; S.std.found = []; toast("Saqlandi ✓"); await stdLoad();
  } catch (x) { toast(x.message); }
  S.std.busy = false; render();
}
async function stdDelete() {
  const e = S.std.sel; if (!e || !(await confirmAsk(`«${e.name}» standartini o'chirasizmi?`))) return;
  try { await api("/api/standards?name=" + encodeURIComponent(e.name), {method: "DELETE"}); S.std.sel = null; await stdLoad(); } catch (x) { toast(x.message); }
}
function stdView() {
  const T = S.std;
  if (T.list === null) { stdLoad(); return el("div", {class: "card"}, spinner()); }
  if (T.sel) {                     // tahrirlash kartasi
    const e = T.sel, num = (k, label, ph) => el("div", {style: "margin-top:10px"}, el("div", {class: "hint"}, label),
      el("input", {inputmode: "decimal", value: e[k] == null ? "" : e[k], placeholder: ph || "", style: "width:100%;box-sizing:border-box", oninput: ev => { e[k] = ev.target.value; }}));
    return el("div", {class: "card"},
      el("div", {style: "font-weight:800"}, e.name),
      el("div", {class: "hint", style: "margin-top:4px"}, "Zakaz shu qadamning karralisiga yaxlitlanadi (masalan qadam 10: 7→10, 15→20)."),
      el("div", {style: "margin-top:10px"}, el("div", {class: "hint"}, "Qadam (bitta pachka/korobka)"),
        el("div", {style: "display:flex;gap:8px;align-items:center"},
          el("button", {class: "more", style: "margin:0;width:48px;font-size:20px", onclick: () => { e.step = Math.max(1, (parseFloat(e.step) || 0) - 1); render(); }}, "−"),
          el("input", {inputmode: "decimal", value: e.step, style: "flex:1;text-align:center;font-size:18px;font-weight:800", oninput: ev => { e.step = ev.target.value; }}),
          el("button", {class: "more", style: "margin:0;width:48px;font-size:20px", onclick: () => { e.step = (parseFloat(e.step) || 0) + 1; render(); }}, "+"))),
      num("min", "Eng kam miqdor (bo'sh = bitta qadam)", "masalan 34"),
      el("div", {style: "margin-top:10px"}, el("div", {class: "hint"}, "Yaxlitlash"),
        el("select", {style: "width:100%", onchange: ev => { e.up = parseFloat(ev.target.value); }},
          UP_OPTS.map(([v, t]) => el("option", {value: v, selected: Math.abs((e.up ?? 0.5) - v) < 1e-9}, t)))),
      el("div", {style: "display:flex;gap:8px;margin-top:14px"},
        el("button", {class: "more", style: "margin:0;flex:1", onclick: () => { T.sel = null; render(); }}, "Bekor"),
        T.list.some(x => x.name === e.name) ? el("button", {class: "more", style: "margin:0;flex:1;color:var(--red,#c0392b)", onclick: stdDelete}, "O'chirish") : null,
        el("button", {class: "more", style: "margin:0;flex:1.4;background:var(--coral);color:#fff", disabled: T.busy, onclick: stdSave}, "Saqlash ✓")));
  }
  return [
    el("div", {class: "card"},
      el("div", {style: "font-weight:800"}, "📏 Standartlar"),
      el("div", {class: "hint", style: "margin:4px 0 8px"}, "«свои» tochkalari otgruzkasida miqdor shu qadamga yaxlitlanadi. Qo'shish uchun mahsulotni qidiring."),
      el("input", {"data-k": "stdq", placeholder: "＋ Mahsulot qo'shish: nomini yozing...", value: T.q, style: "width:100%;box-sizing:border-box",
        oninput: ev => { T.q = ev.target.value; stdFind(); }}),
      T.found.length ? el("div", {style: "margin-top:8px"}, T.found.slice(0, 8).map(p =>
        el("div", {class: "row", style: "cursor:pointer", onclick: () => {
          const ex = T.list.find(x => x.name === p.name);
          T.sel = ex ? {...ex} : {name: p.name, step: 10, min: "", up: 0.5, unit: null}; T.found = []; T.q = ""; render();
        }}, el("div", {class: "grow"}, el("div", {class: "name"}, p.name)), el("div", {class: "end"}, "＋")))) : null),
    T.err ? el("div", {class: "card"}, el("div", {class: "err"}, "⚠️ " + T.err)) : null,
    el("button", {class: "more", style: "margin:0 0 10px;width:100%", disabled: T.checking, onclick: stdCheck},
      T.checking ? "Tekshirilmoqda..." : T.chk ? `🔍 Qayta tekshirish · ${Object.values(T.chk).filter(i => !i.ok).length} ta topilmadi` : "🔍 MoySklad nomlari bilan tekshirish"),
    el("div", {class: "card", style: "padding:6px 12px"},
      !T.list.length ? el("div", {class: "hint", style: "padding:10px"}, "Hali standart yo'q.") :
      T.list.map(x => { const c = T.chk && T.chk[x.name]; return el("div", {style: "border-bottom:1px solid rgba(0,0,0,.06)"}, el("div", {class: "row", style: "cursor:pointer;border:0", onclick: () => { T.sel = {...x}; render(); }},
        el("div", {class: "grow"}, el("div", {class: "name"}, (c ? (c.ok ? "✅ " : "⚠️ ") : "") + x.name),
          el("div", {class: "sub"}, "min " + (x.min || x.step) + (x.up && x.up !== 0.5 ? " · " + (UP_OPTS.find(o => o[0] === x.up) || [0, "maxsus"])[1] : ""))),
        el("div", {class: "end"}, "по " + x.step)),
        c && !c.ok ? el("div", {style: "padding:0 0 10px"},
          el("div", {class: "err", style: "font-size:13px"}, c.suggestions.length ? "MoySklad'da shunday nom yo'q. Qaysi biri?" : "MoySklad'da topilmadi"),
          el("div", {style: "display:flex;flex-wrap:wrap;gap:6px;margin-top:6px"}, c.suggestions.map(n =>
            el("button", {class: "more", style: "margin:0;width:auto;padding:6px 12px;font-size:13px", onclick: () => stdRename(x.name, n)}, n)))) : null); }))];
}


