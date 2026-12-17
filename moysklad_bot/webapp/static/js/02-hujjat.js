/* 02-hujjat.js — Feed Up tezkor otgruzka, hujjat yaratish, Qoldiq (jadval, sanash, ko'chirish), Tarix.
   Mini App bir nechta oddiy <script> fayliga bo'lingan: hammasi index.html dagi tartibda yuklanadi va umumiy o'zgaruvchilarni (S, tg, el, render...) bo'lishadi. */
"use strict";
/* ---------- Feed Up tezkor otgruzka: «09 Корасу 2» → kontragent + 4 xil mahsulot (Vertuno · Перечисление · Договор) ---------- */
const fuKey = (x) => String(x).toLowerCase().replace(/ё/g, "е");
async function fuLoadNames() { try { S.fu.names = (await api("/api/feedup/agents")).names; } catch (e) { toast(e.message); } render(); }
function fuAdd(n) {         // filialni +1 uп qilib qo'shadi (bor bo'lsa — sonini oshiradi)
  const ls = fuLines(), k = ls.findIndex(x => x.trim().toLowerCase().startsWith(n.toLowerCase()) && /^[\s:=xх×*-]*\d+([.,]\d+)?\s*$/i.test(x.trim().slice(n.length)));
  if (k >= 0) { const m = ls[k].trim().slice(n.length).match(/(\d+(?:[.,]\d+)?)/); ls[k] = n + " " + (parseFloat(m[1].replace(",", ".")) + 1); } else ls.push(n + " 1");
  fuSetText(ls.join("\n")); render();
}
const fuLines = () => S.fu.text.split("\n").filter(x => x.trim());
const fuCheck = debounce(async () => {
  const F = S.fu, text = F.text, my = ++F.tok;
  if (!text.trim()) { F.res = null; F.busy = false; return render(); }
  F.busy = true;
  try {
    const r = await api("/api/feedup/parse", {method: "POST", body: {text}});
    if (my !== F.tok) return;
    F.res = r;
  } catch (e) { if (my === F.tok) toast(e.message); }
  if (my === F.tok) { F.busy = false; render(); }
}, 350);
function fuSetText(t) { S.fu.text = t; S.fu.tok++; fuCheck(); }
function fuStep(i, d) {           // «−/+»: matndagi i-qator oxiridagi sonni o'zgartiradi
  const ls = fuLines(), l = S.fu.res.lines[i], n = Math.max(0, (l.packs || 0) + d);
  if (n <= 0) ls.splice(i, 1); else ls[i] = l.name + " " + n;
  S.fu.text = ls.join("\n"); S.fu.tok++; S.fu.res.lines[i].packs = n; fuCheck(); render();
}
const fuCand = (l, i) => l.candidates.find(c => c.id === S.fu.picks[l.name]);
const fuPer = () => S.fu.res.per_pack;
const fuSum = (l) => { const c = fuCand(l); return S.fu.res.products.reduce((a, p, k) => a + (c ? c.prices[k][0] : p.price) * l.packs * fuPer(), 0); };
const fuReady = () => S.fu.res ? S.fu.res.lines.filter(l => !l.error && fuCand(l) && l.packs > 0) : [];
async function fuCreate() {
  const F = S.fu, ready = fuReady(); if (!ready.length || F.busy) return;
  if (!S.storeId) return toast("Avval Omborni tanlang (Hujjat bo'limida)");      // tashkilot (Vertuno) serverda o'zi qo'yiladi
  F.busy = true; F.tok++; render();
  let fail = 0; const done = new Set();
  for (const l of ready) {
    const c = fuCand(l), key = l.name + "|" + c.id + "|" + l.packs;
    F.rids[key] = F.rids[key] || uuid();
    try {
      const d = await api("/api/documents", {method: "POST", body: {
        request_id: F.rids[key], direction: "demand", organization_id: S.orgId || "", store_id: S.storeId,
        counterparty_id: c.id, counterparty_name: c.name, comment: "", state_name: "Договор",
        items: S.fu.res.products.map(p => ({product_id: p.id, quantity: l.packs * fuPer(), price: null}))}});
      F.log.unshift({id: d.id, name: d.name, agent: c.name, packs: l.packs});
      done.add(l.raw);
      try { const r = JSON.parse(localStorage.getItem("fu_recent") || "[]").filter(x => x !== l.name); r.unshift(l.name); localStorage.setItem("fu_recent", JSON.stringify(r.slice(0, 8))); } catch (_) {}
    } catch (e) { fail++; l.error = e.message; }
    render();
  }
  F.text = fuLines().filter(x => !done.has(x.trim())).join("\n");
  if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred(fail ? "error" : "success");
  F.busy = false; F.res = null; if (F.text) fuCheck(); render();
}
function feedView() {
  const F = S.fu, R = F.res;
  let recent = []; try { recent = JSON.parse(localStorage.getItem("fu_recent") || "[]"); } catch (_) {}
  const out = [
    el("div", {style: "display:flex;align-items:center;gap:8px;margin:0 0 10px"},
      el("button", {class: "ghost", style: "margin:0;width:auto;padding:8px 14px", onclick: () => { F.open = false; render(); }}, "‹"),
      el("div", {style: "font-weight:800;font-size:18px"}, "🍦 Feed Up"),
      el("div", {class: "hint", style: "margin-left:auto"}, "Vertuno · Перечисление · Договор")),
    el("div", {class: "card"},
      el("textarea", {rows: 3, "data-k": "futext", placeholder: "09 Корасу 2   (filial + uп soni)\nHar qatorga bittadan", style: "width:100%;box-sizing:border-box",
        oninput: e => { F.text = e.target.value; F.tok++; fuCheck(); }}, F.text),
      recent.length ? el("div", {class: "scrollx", style: "display:flex;gap:6px;margin-top:8px"}, recent.map(n =>
        el("button", {class: "more", style: "margin:0;padding:6px 12px;width:auto;white-space:nowrap;font-size:13px", onclick: () => fuAdd(n)}, "+ " + n))) : null,
      el("button", {class: "ghost", style: "margin:8px 0 0;padding:8px 12px", onclick: () => { F.all = !F.all; if (F.all && !F.names) fuLoadNames(); render(); }},
        F.all ? "▴ Yopish" : "📋 Barcha filiallar"),
      F.all ? el("div", {style: "margin-top:8px"},
        el("input", {"data-k": "fuq", placeholder: "Filial qidirish...", value: F.q, oninput: e => { F.q = e.target.value; render(); }}),
        el("div", {style: "display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;max-height:260px;overflow-y:auto"},
          !F.names ? spinner() : F.names.filter(n => !F.q.trim() || fuKey(n).includes(fuKey(F.q))).map(n =>
            el("button", {class: "more", style: "margin:0;padding:6px 12px;width:auto;font-size:13px", onclick: () => fuAdd(n)}, "+ " + n)))) : null)];
  if (F.busy && !R && F.text.trim()) out.push(el("div", {class: "card"}, spinner()));
  if (R && R.missing.length) out.push(el("div", {class: "card"}, el("div", {class: "err"}, "⚠️ MoySklad'da topilmadi: " + R.missing.join(", "))));
  if (R) R.lines.forEach((l, i) => {
    if (l.pick && !(l.name in F.picks)) F.picks[l.name] = l.pick;
    const c = fuCand(l), warn = c && c.prices.some(x => !x[1]);
    out.push(el("div", {class: "card", style: "padding:12px"},
      el("div", {style: "display:flex;align-items:center;gap:8px"},
        el("div", {style: "flex:1;min-width:0"},
          el("div", {style: "font-weight:800;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"}, c ? c.name : l.name),
          c ? el("div", {class: "hint"}, l.packs * fuPer() + " dona × 4 xil · " + fmt(fuSum(l)) + " so'm" + (c.price_type ? " · " + c.price_type : "")) : null),
        l.packs ? el("div", {style: "display:flex;align-items:center;gap:6px"},
          el("button", {class: "more", style: "margin:0;width:42px;padding:10px 0;font-size:18px", onclick: () => fuStep(i, -1)}, "−"),
          el("b", {style: "min-width:26px;text-align:center;font-size:18px"}, String(l.packs)),
          el("button", {class: "more", style: "margin:0;width:42px;padding:10px 0;font-size:18px", onclick: () => fuStep(i, 1)}, "+")) : null),
      l.error ? el("div", {class: "err", style: "margin-top:6px"}, "⚠️ " + l.error) : null,
      !l.error && l.candidates.length && (!c || l.ambiguous) ? el("select", {style: "margin-top:8px;width:100%", onchange: e => { F.picks[l.name] = e.target.value; render(); }},
        el("option", {value: ""}, "Filialni tanlang..."),
        l.candidates.map(x => el("option", {value: x.id, selected: F.picks[l.name] === x.id}, x.name))) : null,
      warn ? el("div", {class: "err", style: "margin-top:6px"}, "⚠️ «" + (c.price_type || "narx turi yo'q") + "» narxi topilmadi") : null));
  });
  if (F.log.length) out.push(el("div", {class: "card", style: "padding:12px"},
    el("div", {class: "hint", style: "margin-bottom:6px"}, "Yaratildi"),
    F.log.slice(0, 10).map(d => el("div", {class: "row", style: "cursor:pointer", onclick: () => openDoc("demand", d.id)},
      el("div", {class: "grow"}, el("div", {class: "name"}, "✅ " + d.agent), el("div", {class: "sub"}, d.packs + " уп")),
      el("div", {class: "end"}, "№" + d.name)))));
  out.push(el("div", {style: "height:96px"}));
  const ready = fuReady();
  if (ready.length || F.busy) out.push(el("div", {class: "bar"},
    el("div", {class: "dock"},
      el("div", {class: "sm"}, el("small", {}, ready.length + " ta otgruzka"), el("b", {id: "bartotal"}, fmt(ready.reduce((a, l) => a + fuSum(l), 0)) + " so'm")),
      el("button", {disabled: F.busy, onclick: fuCreate}, F.busy ? "Yaratilmoqda..." : "Yaratish ✓"))));
  return out;
}

function problem() {
  if (!S.orgId) return "Tashkilotni tanlang";
  if (!S.storeId) return "Omborni tanlang";
  if (S.dir !== "loss" && !S.cp) return "Kontragentni tanlang";
  const p = pay();
  if (p && p.required && !S.payId) return "Тип оплаты ni tanlang";
  if (!S.cart.length) return "Mahsulot qo'shing";
  if (S.cart.some(i => !(Number(i.qty) > 0))) return "Miqdor noldan katta bo'lishi kerak";
  return null;
}

function confirmAsk(text) {
  return new Promise(res => {
    if (tg && tg.showConfirm) tg.showConfirm(text, ok => res(!!ok));
    else res(window.confirm(text));
  });
}

async function submit() {
  if (S.sending) return;
  const bad = problem();
  if (bad) return toast(bad);
  const names = {o: S.boot.organizations.find(o => o.id === S.orgId), s: S.boot.stores.find(s => s.id === S.storeId)};
  const ok = await confirmAsk(`${DIRS[S.dir]}\n🏢 ${names.o.name}\n🏬 ${names.s.name}\n${S.cart.length} ta mahsulot · ${fmt(total())} so'm\n\n${S.dir === "customerorder" ? "Zakaz" : "Hujjat"} yaratilsinmi?`);
  if (!ok) return;
  S.sending = true; render();
  try {
    S.done = await api("/api/documents", {method: "POST", body: {
      request_id: S.rid, direction: S.dir, organization_id: S.orgId, store_id: S.storeId,
      counterparty_id: S.cp ? S.cp.id : null, counterparty_name: S.cp ? S.cp.name : "",
      payment_id: S.payId || null, comment: S.comment, moment: S.when || null, sobran: S.dir === "customerorder" && S.sobran,
      items: S.cart.map(i => ({product_id: i.id, quantity: Number(i.qty), price: i.price === "" ? null : Number(i.price)})),
    }});
    if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred("success");
    if (S.done && S.done.warning) toast(S.done.warning);
  } catch (e) { toast(e.message); }
  S.sending = false; render();
}

const saveDefaults = debounce(() => {
  api("/api/settings", {method: "POST", body: {organization_id: S.orgId, store_id: S.storeId}}).catch(() => {});
}, 400);

/* --- qoldiq --- */
const stockSearch = debounce(async () => {
  const q = S.stockQ.trim();
  if (q.length < 2 || (S.stockMode !== "view" && !S.stockStore)) { S.stockRes = null; return render(); }
  try {
    const qs = "q=" + encodeURIComponent(q) + (S.stockStore ? "&store_id=" + S.stockStore : "");
    const url = S.stockStore ? "/api/stock?" + qs : "/api/stock-matrix?" + qs;   // «Barcha omborlar» — har ombor yonma-yon
    S.stockRes = {key: q + "|" + S.stockStore, rows: await api(url)};
  } catch (e) { toast(e.message); S.stockRes = null; }
  render();
}, 700);

function stockView() {
  if (S.role === "sklad") return countView();    // skladchi: faqat sanash
  const mode = el("div", {class: "seg2 plain", role: "tablist"}, [["view", "Ko'rish"], ["count", "Sanash"], ["move", "Ko'chirish"]].map(([k, t]) =>
    el("button", {class: S.stockMode === k ? "on" : "", role: "tab", "aria-selected": S.stockMode === k ? "true" : "false", onclick: () => {
      S.stockMode = k; S.stockRes = null; Object.assign(S.cnt, {prev: null, mprev: null, done: null, vals: {}, names: {}, src: {}}); stockSearch(); render(); }}, t)));
  return [mode, ...(S.stockMode === "count" ? countView() : S.stockMode === "move" ? moveView() : stockViewBody())];
}

/* --- sanash: haqiqiy sonni yozib, qoldiqni to'g'rilash --- */
const cntNum = v => { const n = parseFloat(String(v).replace(",", ".")); return isFinite(n) && n >= 0 ? n : null; };

function countRow(r) {
  const C = S.cnt, v = C.vals[r.id], num = cntNum(v === undefined ? "" : v);
  const diff = num === null ? null : num - r.stock;
  return el("div", {class: "row", style: "cursor:default;flex-wrap:wrap"},
    el("div", {class: "grow"}, el("div", {class: "name"}, r.name),
      el("div", {class: "sub"}, (r.article ? r.article + " · " : "") + "Tizimda: " + fmt(r.stock))),
    el("div", {class: "end", style: "display:flex;gap:6px;align-items:center"},
      r.stock ? el("button", {class: "ghost", style: "margin:0;width:auto;padding:8px 10px" + (v === "0" ? ";background:var(--coral);color:#fff" : ""),
        "aria-label": r.name + " tugadi", onclick: () => {
          if (v === "0") delete C.vals[r.id]; else { C.vals[r.id] = "0"; C.names[r.id] = r.name; } render(); }}, "Tugadi") : null,
      el("input", {"data-k": "cnt-" + r.id, type: "text", inputmode: "decimal", placeholder: "Haqiqiy son",
      value: v === undefined ? "" : v, style: "width:110px;text-align:right",
      oninput: e => { const x = e.target.value; if (x.trim() === "") delete C.vals[r.id]; else { C.vals[r.id] = x; C.names[r.id] = r.name; } render(); }})),
    diff ? el("div", {class: "sub", style: "width:100%;margin-top:4px"},
      diff > 0 ? "Ortiqcha: +" + fmt(diff) + (C.src[r.id] ? " → Перемещение (" + storeName(C.src[r.id]) + " dan)" : " (Оприходование)") : "Kam: −" + fmt(-diff) + " (Списание)") : null,
    diff > 0 && S.role !== "sklad" ? el("div", {style: "width:100%;margin-top:4px"},
      select(S.boot.stores.filter(x => x.id !== S.stockStore), C.src[r.id] || "", v => { if (v) C.src[r.id] = v; else delete C.src[r.id]; render(); }, "Yangi tovar (Оприходование)")) : null);
}

function cntItems(src) {
  return src.map(x => ({product_id: x.id || x.product_id, name: x.name, counted: x.counted, from_store: x.from_store || null}));
}

async function cntPreview() {
  const C = S.cnt; if (C.busy) return;
  const items = Object.keys(C.vals).map(id => ({product_id: id, name: C.names[id], counted: cntNum(C.vals[id]), from_store: C.src[id] || ""}));
  if (items.some(i => i.counted === null)) return toast("Son noto'g'ri yozilgan (faqat 0 yoki musbat son).");
  C.busy = true; render();
  try { C.prev = await api("/api/count/preview", {method: "POST", body: {store_id: S.stockStore, items}}); }
  catch (e) { toast(e.message); }
  C.busy = false; render();
}

async function cntApply() {
  const C = S.cnt; if (C.busy || !C.prev) return;
  const big = C.prev.filter(r => r.big && r.kind);
  if (big.length && !(await confirmAsk("Katta farq: " + big.slice(0, 3).map(r => r.name).join(", ") + (big.length > 3 ? " ..." : "") + ". Ishonchingiz komilmi?"))) return;
  const orgId = S.orgId || (S.boot.organizations[0] || {}).id;
  C.busy = true; render();
  try {
    C.done = await api("/api/count/apply", {method: "POST", body: {store_id: S.stockStore, org_id: orgId, items: cntItems(C.prev)}});
    C.vals = {}; C.names = {}; C.src = {}; C.prev = null; S.stockRes = null;
  } catch (e) { toast(e.message); }
  C.busy = false; render();
}

// Skladchi: ombordagi qoldig'i bor barcha guruh tovarlari — ro'yxatdan tugaganlarini «Tugadi» bilan belgilaydi
async function cntGroupList() {
  const C = S.cnt; if (C.listBusy || !S.stockStore) return;
  C.listBusy = true; render();
  try {
    const rows = await api("/api/sklad/list?store_id=" + encodeURIComponent(S.stockStore));
    S.stockQ = ""; S.stockRes = {key: "|" + S.stockStore, rows};
    if (!rows.length) toast("Bu omborda guruhdan qoldig'i bor tovar yo'q.");
  } catch (e) { toast(e.message); }
  C.listBusy = false; render();
}

async function cntHistory() {
  try { S.cnt.hist = await api("/api/count/history"); } catch (e) { toast(e.message); }
  render();
}

const storeName = id => (S.boot.stores.find(x => x.id === id) || {}).name || "?";

/* --- ko'chirish: tovar boshqa skladniki bo'lsa, Перемещение bilan joyini to'g'rilash --- */
function mvRow(r) {
  const C = S.cnt, v = C.vals[r.id];
  return el("div", {class: "row", style: "cursor:default;flex-wrap:wrap"},
    el("div", {class: "grow"}, el("div", {class: "name"}, r.name),
      el("div", {class: "sub"}, (r.article ? r.article + " · " : "") + "Manbada (tizim): " + fmt(r.stock))),
    el("div", {class: "end"}, el("input", {"data-k": "mv-" + r.id, type: "text", inputmode: "decimal", placeholder: "Necha dona",
      value: v === undefined ? "" : v, style: "width:110px;text-align:right",
      oninput: e => { const x = e.target.value; if (x.trim() === "") delete C.vals[r.id]; else { C.vals[r.id] = x; C.names[r.id] = r.name; } render(); }})));
}

async function mvPreview() {
  const C = S.cnt; if (C.busy) return;
  const items = Object.keys(C.vals).map(id => ({product_id: id, name: C.names[id], qty: cntNum(C.vals[id])}));
  if (items.some(i => !i.qty)) return toast("Son 0 dan katta bo'lishi kerak.");
  C.busy = true; render();
  try { C.mprev = await api("/api/move/preview", {method: "POST", body: {from_store: S.stockStore, to_store: C.mvTo, items}}); }
  catch (e) { toast(e.message); }
  C.busy = false; render();
}

async function mvApply() {
  const C = S.cnt; if (C.busy || !C.mprev) return;
  const orgId = S.orgId || (S.boot.organizations[0] || {}).id;
  C.busy = true; render();
  try {
    C.done = await api("/api/move/apply", {method: "POST", body: {from_store: S.stockStore, to_store: C.mvTo, org_id: orgId,
      items: C.mprev.map(r => ({product_id: r.product_id, name: r.name, qty: r.qty}))}});
    C.vals = {}; C.names = {}; C.mprev = null; S.stockRes = null;
  } catch (e) { toast(e.message); }
  C.busy = false; render();
}

function moveView() {
  const C = S.cnt, key = S.stockQ.trim() + "|" + S.stockStore, n = Object.keys(C.vals).length;
  if (C.done) return countView();
  if (C.mprev) return [el("div", {class: "card"},
    el("label", {}, storeName(S.stockStore) + " → " + storeName(C.mvTo)),
    C.mprev.map(r => el("div", {class: "row", style: "cursor:default"}, el("div", {class: "grow"}, el("div", {class: "name"}, r.name),
      el("div", {class: "sub"}, "Ko'chiriladi: " + fmt(r.qty) + " · manbada: " + fmt(r.from_stock) + (r.short ? "  ⚠️ yetmaydi, manba minusga tushadi" : ""))))),
    el("button", {class: "more", disabled: C.busy, onclick: mvApply}, C.busy ? "Saqlanmoqda..." : "✅ Tasdiqlash"),
    el("button", {class: "ghost", disabled: C.busy, onclick: () => { C.mprev = null; render(); }}, "Orqaga"))];
  return [
    el("div", {class: "card"},
      el("label", {}, "📤 Qayerdan"),
      select(S.boot.stores, S.stockStore, v => { S.stockStore = v; if (C.mvTo === v) C.mvTo = ""; C.vals = {}; C.names = {}; stockSearch(); render(); }, "Omborni tanlang..."),
      el("label", {}, "📥 Qayerga"),
      select(S.boot.stores.filter(x => x.id !== S.stockStore), C.mvTo, v => { C.mvTo = v; render(); }, "Omborni tanlang..."),
      el("label", {}, "🔎 Mahsulot"),
      el("input", {"data-k": "stock", type: "search", placeholder: "Nom yoki artikul...", value: S.stockQ,
        oninput: e => { S.stockQ = e.target.value; stockSearch(); }})),
    !S.stockStore || !C.mvTo ? el("div", {class: "empty"}, "Avval «Qayerdan» va «Qayerga» omborlarini tanlang")
      : S.stockRes && S.stockRes.key === key ? el("div", {class: "card"},
          S.stockRes.rows.length ? S.stockRes.rows.map(mvRow) : el("div", {class: "empty"}, "Mahsulot topilmadi"))
      : el("div", {class: "empty"}, "Mahsulot nomini yozing, ko'chiriladigan sonni kiriting"),
    n && C.mvTo ? el("div", {class: "card"},
      el("button", {class: "more", disabled: C.busy, onclick: mvPreview}, C.busy ? "Hisoblanmoqda..." : "Ko'chirish (" + n + " ta) →"),
      el("button", {class: "ghost", onclick: () => { C.vals = {}; C.names = {}; render(); }}, "Tozalash")) : null,
  ];
}

function countView() {
  const C = S.cnt, key = S.stockQ.trim() + "|" + S.stockStore, n = Object.keys(C.vals).length;
  if (C.done) return [el("div", {class: "card"},
    el("div", {class: "name"}, "✅ Saqlandi"),
    C.done.docs.map(d => el("div", {class: "sub"}, d.label + " №" + d.name + (d.added ? " (bugungi hujjatga qo'shildi)" : " (yangi hujjat)") + " · " + d.positions + " ta pozitsiya")),
    el("div", {class: "sub"}, "O'zgargan: " + C.done.changed + ", o'zgarmagan: " + C.done.unchanged),
    el("button", {class: "more", onclick: () => { C.done = null; render(); }}, "Davom etish"))];
  if (C.prev) return [el("div", {class: "card"},
    el("label", {}, "Tekshiring: tizimdagi son → siz yozgan son"),
    C.prev.map(r => el("div", {class: "row", style: "cursor:default;flex-wrap:wrap"},
      el("div", {class: "grow"}, el("div", {class: "name"}, r.name),
        el("div", {class: "sub"}, fmt(r.system) + " → " + fmt(r.counted) + (r.kind ? "  (" + (r.diff > 0 ? "+" : "−") + fmt(Math.abs(r.diff)) + ")" : "  o'zgarish yo'q") + (r.big && r.kind ? "  ⚠️ katta farq" : "") + (r.kind === "move" ? "  🔄 " + storeName(r.from_store) + " dan Перемещение" + (r.short ? "  ⚠️ u skladda tizim bo'yicha faqat " + fmt(r.from_stock) : "") : ""))))),
    el("button", {class: "more", disabled: C.busy, onclick: cntApply}, C.busy ? "Saqlanmoqda..." : "✅ Tasdiqlash"),
    el("button", {class: "ghost", disabled: C.busy, onclick: () => { C.prev = null; render(); }}, "Orqaga"))];
  return [
    el("div", {class: "card"},
      el("label", {}, "🏬 Ombor"),
      select(S.boot.stores, S.stockStore, v => { S.stockStore = v; C.vals = {}; C.names = {}; stockSearch(); render(); }, "Omborni tanlang..."),
      el("label", {}, "🔎 Mahsulot"),
      el("input", {"data-k": "stock", type: "search", placeholder: "Nom yoki artikul...", value: S.stockQ,
        oninput: e => { S.stockQ = e.target.value; stockSearch(); }})),
    !S.stockStore ? el("div", {class: "empty"}, "Avval omborni tanlang")
      : S.stockRes && S.stockRes.key === key ? el("div", {class: "card"},
          S.stockRes.rows.length ? S.stockRes.rows.map(countRow) : el("div", {class: "empty"}, "Mahsulot topilmadi"))
      : el("div", {class: "empty"}, "Mahsulot nomini yozing, haqiqiy sonni kiriting"),
    S.role === "sklad" && S.stockStore ? el("button", {class: "ghost", disabled: C.listBusy, onclick: cntGroupList},
      C.listBusy ? "Yuklanmoqda..." : "📋 Guruhdagi tovarlar (qoldig'i borlari)") : null,
    n ? el("div", {class: "card"},
      el("button", {class: "more", disabled: C.busy, onclick: cntPreview}, C.busy ? "Hisoblanmoqda..." : "Saqlash (" + n + " ta) →"),
      el("button", {class: "ghost", onclick: () => { C.vals = {}; C.names = {}; render(); }}, "Tozalash")) : null,
    el("button", {class: "ghost", onclick: cntHistory}, "📜 Sanash tarixi"),
    C.hist ? el("div", {class: "card"}, C.hist.length ? C.hist.map(h => el("div", {class: "row", style: "cursor:default"},
      el("div", {class: "grow"}, el("div", {class: "name"}, h.name),
        el("div", {class: "sub"}, fmtTs(h.ts) + " · " + (h.store_name || "") + " · " + fmt(h.system) + " → " + fmt(h.counted) + " · №" + (h.doc_name || "?"))))) : el("div", {class: "empty"}, "Hali sanash yo'q")) : null,
  ];
}

/* Ko'rish: barcha mahsulotlar × omborlar jadvali (qidiruv, filtr, bosilganda ochiladigan ombor-bar'lar) */
const STORE_COLORS = ["var(--s0)", "var(--s1)", "var(--s2)", "var(--s3)"];
const stockTableLoad = debounce(async () => {
  const key = S.stockQ.trim() + "|" + S.stockFilter;
  try { S.stockTbl = {key, ts: Date.now(), data: await api("/api/stock-table?filter=" + S.stockFilter + "&q=" + encodeURIComponent(S.stockQ.trim()))}; }
  catch (e) { S.stockTbl = {key, ts: Date.now(), error: e.message}; toast(e.message); }
  S.stockTblWant = false;
  render();
}, 300);

function stockCell(v, low) { return el("span", {class: v <= 0 ? "z" : v < low ? "lo" : ""}, fmt(v)); }

function stockGo(mode, r, stores) {            // «Sanash» / «Ko'chirish»: eng ko'p qoldiqli ombor bilan shu mahsulotga o'tadi
  const order = r.stock.map((v, i) => [v, i]).sort((a, b) => b[0] - a[0]);
  const from = stores[order[0][1]].id;
  const to = (stores[order.filter(o => stores[o[1]].id !== from).pop()[1]] || {}).id || "";
  S.stockMode = mode; S.stockStore = from; S.stockQ = r.name; S.stockRes = null;
  Object.assign(S.cnt, {prev: null, mprev: null, done: null, vals: {}, names: {}, src: {}, mvTo: mode === "move" ? to : ""});
  stockSearch(); render();
}

function stockViewBody() {
  const key = S.stockQ.trim() + "|" + S.stockFilter;
  const stale = !S.stockTbl || S.stockTbl.key !== key || Date.now() - S.stockTbl.ts > 20000;   // 20 soniyadan eskirsa — jimgina yangilanadi
  if (stale && !S.stockTblWant) { S.stockTblWant = true; stockTableLoad(); }
  const T = S.stockTbl && S.stockTbl.data, loaded = !!S.stockTbl && S.stockTbl.key === key;
  const setFilter = f => { S.stockFilter = f; S.stockOpen = ""; S.stockTblWant = false; render(); };
  const head = [
    el("div", {class: "sbox"}, icon("search"),
      el("input", {"data-k": "stock", type: "search", placeholder: "Mahsulot qidirish", value: S.stockQ, "aria-label": "Mahsulot qidirish",
        oninput: e => { S.stockQ = e.target.value; S.stockOpen = ""; S.stockTblWant = true; stockTableLoad(); }})),
    el("div", {class: "chips", role: "group", "aria-label": "Filtr"}, [["all", "Hammasi"], ["out", "Tugagan"], ["low", "Kam qolgan"]].map(([k, t]) =>
      el("button", {class: S.stockFilter === k ? "on" : "", "aria-pressed": S.stockFilter === k ? "true" : "false", onclick: () => setFilter(k)}, t)))
  ];
  if (!T) return [...head, S.stockTbl && S.stockTbl.error ? el("div", {class: "empty"}, S.stockTbl.error) : el("div", {class: "empty"}, "Yuklanmoqda...")];
  const stores = T.stores, cols = Math.min(stores.length, 4);
  const table = el("div", {class: "stt", style: "--cols:" + cols + (loaded ? "" : ";opacity:.55")},
    el("div", {class: "hd"}, el("span", {}, "Mahsulot"), stores.slice(0, cols).map((st, i) => el("span", {class: "c" + i, title: st.name}, st.short)), el("span", {}, "Jami")),
    T.rows.length ? T.rows.map(r => {
      const open = S.stockOpen === r.id;
      const tr = el("button", {class: "tr", "aria-expanded": open ? "true" : "false", onclick: () => { S.stockOpen = open ? "" : r.id; render(); }},
        el("span", {class: "nm"}, r.name), r.stock.slice(0, cols).map(v => stockCell(v, T.low_cell)), el("span", {class: "tot"}, fmt(r.total)));
      if (!open) return el("div", {class: "row2"}, tr);
      const max = Math.max(1, ...r.stock);
      return el("div", {class: "row2 open"}, tr,
        stores.map((st, i) => el("div", {class: "sbar", style: "--c:" + STORE_COLORS[i % 4]},
          el("span", {class: "schip"}, st.name.replace(/\s*Склад$/i, "")),
          el("span", {class: "trk"}, el("i", {style: "width:" + Math.max(0, Math.min(100, r.stock[i] / max * 100)) + "%"})),
          el("b", {class: r.stock[i] <= 0 ? "z" : r.stock[i] < T.low_cell ? "lo" : ""}, fmt(r.stock[i])))),
        el("div", {class: "meta"}, el("span", {}, "Rezerv: " + fmt(r.reserve)), el("span", {}, "Mavjud: ", el("b", {}, fmt(r.available)))),
        el("div", {class: "sacts"},
          el("button", {onclick: () => stockGo("count", r, stores)}, icon("count"), "Sanash"),
          el("button", {onclick: () => stockGo("move", r, stores)}, icon("move"), "Ko'chirish")));
    }) : el("div", {class: "empty"}, S.stockQ.trim() || S.stockFilter !== "all" ? "Mahsulot topilmadi" : "Qoldiq ma'lumoti yo'q"),
    T.count > T.rows.length ? el("div", {class: "cnt"}, T.rows.length + " / " + T.count + " ta ko'rsatildi — qidiruv bilan toraytiring") : null);
  return [...head, table];
}

/* --- tarix --- */
const TYPE_FILTERS = [["", "Hammasi"], ["supply", "📥 Kirim"], ["demand", "📤 Chiqim"], ["loss", "🗑️ Списание"], ["customerorder", "🧾 Zakaz"]];

function fmtTs(ts) {            // epoch (soniya) -> "19.11.2026 14:05"
  if (!ts) return "";
  return new Date(ts * 1000).toLocaleString("ru-RU",
    {day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit"}).replace(",", "");
}
function fmtMoment(m) {         // MoySklad vaqti (Moskva, UTC+3): "2026-11-19 14:05:00" -> Toshkent vaqti "19.11.2026 16:05"
  const x = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(m || "");
  if (!x) return m || "";
  const t = new Date(Date.UTC(+x[1], +x[2] - 1, +x[3], +x[4] - 3 + 5, +x[5]));   // MSK -> UTC -> Toshkent
  const p = n => String(n).padStart(2, "0");
  return `${p(t.getUTCDate())}.${p(t.getUTCMonth() + 1)}.${t.getUTCFullYear()} ${p(t.getUTCHours())}:${p(t.getUTCMinutes())}`;
}

const _p2 = n => String(n).padStart(2, "0");
function nowLocal() {            // hozirgi Toshkent vaqti "YYYY-MM-DDTHH:MM" (qurilma vaqt zonasidan qat'i nazar)
  const t = new Date(Date.now() + 5 * 3600e3);
  return `${t.getUTCFullYear()}-${_p2(t.getUTCMonth() + 1)}-${_p2(t.getUTCDate())}T${_p2(t.getUTCHours())}:${_p2(t.getUTCMinutes())}`;
}
function momentToLocal(m) {      // MoySklad (Moskva) -> Toshkent, input uchun
  const x = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(m || "");
  if (!x) return nowLocal();
  const t = new Date(Date.UTC(+x[1], +x[2] - 1, +x[3], +x[4] + 2, +x[5]));
  return `${t.getUTCFullYear()}-${_p2(t.getUTCMonth() + 1)}-${_p2(t.getUTCDate())}T${_p2(t.getUTCHours())}:${_p2(t.getUTCMinutes())}`;
}
async function saveMoment() {
  const D = S.od; if (!D || !D.whenEdit || D.whenEdit.busy) return;
  const v = D.whenEdit.value;
  if (!v) return toast("Sana va soatni kiriting");
  D.whenEdit.busy = true; render();
  try {
    const url = D.kind ? `/api/docs/${D.kind}/${encodeURIComponent(D.id)}/moment` : `/api/orders/${encodeURIComponent(D.id)}/moment`;
    const r = await api(url, {method: "POST", body: {moment: v}});
    D.det.moment = r.moment; D.whenEdit = null; toast("✅ Sana va soat o'zgartirildi", true);
  } catch (e) { D.whenEdit.busy = false; toast(e.message); }
  render();
}
function whenRow(D) {
  const o = D.det;
  if (D.whenEdit) return el("div", {class: "card"}, el("h3", {}, "🕒 Sana va soat"),
    el("input", {"data-k": "odwhen", type: "datetime-local", value: D.whenEdit.value, oninput: e => { D.whenEdit.value = e.target.value; }}),
    el("div", {style: "display:flex;gap:8px"},
      el("button", {class: "more", style: "flex:1;margin:12px 0 0", onclick: () => { D.whenEdit = null; render(); }}, "Bekor"),
      el("button", {class: "more", style: "flex:1;margin:12px 0 0", disabled: D.whenEdit.busy, onclick: saveMoment}, D.whenEdit.busy ? "Saqlanmoqda..." : "Saqlash")),
    o.has_demand ? el("div", {class: "hint", style: "margin-top:8px"}, "Otgruzka sanasi ham o'zgaradi.") : null);
  return el("div", {class: "card"}, el("div", {class: "kv"}, el("span", {class: "hint"}, "🕒 Sana va soat"), el("b", {}, fmtMoment(o.moment))),
    el("button", {class: "more", onclick: () => { D.whenEdit = {value: momentToLocal(o.moment), busy: false}; render(); }}, "✏️ Sanani o'zgartirish"));
}

function resetHistory() {       // ekran qayta ochilganda yangi ma'lumot olinadi
  Object.assign(S.hist, {rows: null, more: false, n: 20, loading: false, err: null, tok: S.hist.tok + 1});
}

async function loadHistory(append) {
  const H = S.hist, my = ++H.tok;
  H.loading = true; H.err = null; render();
  try {
    let d;
    if (H.mode === "own") {
      const qs = new URLSearchParams({type: H.type, mine: H.mine ? "1" : "", offset: append && H.rows ? H.rows.length : 0});
      d = await api("/api/history/own?" + qs);
      if (my !== H.tok) return;
      H.rows = append && H.rows ? H.rows.concat(d.rows) : d.rows;
    } else {
      d = await api("/api/history/moysklad?" + new URLSearchParams({type: H.type || "all", limit: H.n}));
      if (my !== H.tok) return;
      H.rows = d.rows;
    }
    H.more = d.more;
  } catch (e) {
    if (my !== H.tok) return;
    H.err = e.message; if (!H.rows) H.rows = [];
  }
  H.loading = false; render();
}

function histRow(r) {
  const own = S.hist.mode === "own";
  const when = own ? fmtTs(r.created_at) : fmtMoment(r.moment);
  const who = own ? [r.user_name, r.counterparty].filter(Boolean).join(" · ") : r.agent;
  const amount = own ? r.total : r.sum;
  const src = own ? ({chat: "chat", app: "ilova"})[r.source] : null;
  const meta = DIR_META[r.type] || {emoji: "📄", title: r.type};
  const msId = own ? r.ms_id : r.id;
  return el("div", {class: "row", style: "cursor:pointer;flex-wrap:wrap",
    onclick: () => { if (NAK_TYPES.includes(r.type) && msId) openDoc(r.type, msId); }},
    el("div", {class: "ico t-" + r.type}, meta.icon ? icon(meta.icon) : meta.emoji),
    el("div", {class: "grow"},
      el("div", {class: "name"}, `${meta.title} · № ${r.name}`,
        NAK_TYPES.includes(r.type) && msId ? el("span", {class: "tag"}, "🧾") : null),
      el("div", {class: "sub"}, when + (who ? " · " + who : ""))),
    el("div", {class: "end col"}, amount ? fmt(amount) : "",
      src ? el("span", {class: "tag"}, src) : null,
      !own && r.draft ? el("span", {class: "tag"}, "o'tkazilmagan") : null),
    null);
}

function historyView() {
  const H = S.hist;
  if (H.rows === null && !H.loading) { H.loading = true; setTimeout(() => loadHistory(false), 0); }
  const change = patch => { Object.assign(H, patch); resetHistory(); render(); };
  const seg = (opts, cur, key) => el("div", {class: "seg"}, opts.map(([k, v]) =>
    el("button", {class: cur === k ? "on" : "", onclick: () => cur !== k && change({[key]: k})}, v)));
  return [
    el("div", {class: "card"},
      seg([["own", "📱 Bot va ilova"], ["ms", "☁️ MoySklad"]], H.mode, "mode"),
      seg(TYPE_FILTERS, H.type, "type"),
      H.mode === "own" ? seg([[false, "Hammasi"], [true, "Faqat meniki"]], H.mine, "mine") : null),
    el("div", {class: "card"},
      H.rows === null || (H.loading && !H.rows) ? el("div", {class: "center"}, el("div", {class: "spin"}), "Yuklanmoqda...") :
      H.err ? el("div", {class: "err"}, "⚠️ " + H.err, el("button", {class: "more", onclick: () => { resetHistory(); render(); }}, "Qayta urinish")) :
      !H.rows.length ? el("div", {class: "empty"}, H.mode === "own" ? "Hali hujjat yaratilmagan" : "MoySklad'da hujjat topilmadi") :
      [el("div", {class: "list"}, H.rows.map(histRow)),
       H.more ? el("button", {class: "more", disabled: H.loading, onclick: () => { if (H.mode === "ms") H.n += 20; loadHistory(H.mode === "own"); }},
         H.loading ? "Yuklanmoqda..." : "Yana yuklash") : null])
  ];
}

