/* 06-mijoz.js — Mijoz statistikasi va qarzni to'lov bilan yopish.
   Mini App bir nechta oddiy <script> fayliga bo'lingan: hammasi index.html dagi tartibda yuklanadi va umumiy o'zgaruvchilarni (S, tg, el, render...) bo'lishadi. */
"use strict";
/* ---------- Mijoz: kontragentlar bo'yicha buyurtma statistikasi ---------- */
const PERIODS = [[7, "Hafta"], [30, "Oy"], [365, "Yil"]];
const PERIOD_LONG = {7: "oxirgi 7 kun", 30: "oxirgi 30 kun", 365: "oxirgi 365 kun"};
const fmtDay = m => fmtMoment(m).slice(0, 10);

function resetCust() { Object.assign(S.cu, {data: null, loading: false, err: null, tok: S.cu.tok + 1}); }

async function loadCust(refresh) {
  const H = S.cu, my = ++H.tok;
  H.loading = true; H.err = null; render();
  try {
    const d = await api("/api/customers?" + new URLSearchParams({days: H.days, refresh: refresh ? "1" : ""}));
    if (my !== H.tok) return;
    H.data = d;
  } catch (e) {
    if (my !== H.tok) return;
    H.err = e.message; if (!H.data) H.data = {rows: [], clients: 0, orders: 0, sum: 0};
  }
  H.loading = false; render();
}

function custRow(c) {
  return el("div", {class: "row", onclick: () => openCustomer(c.id)},
    el("div", {class: "ico t-cust"}, (c.name.trim()[0] || "?").toUpperCase()),
    el("div", {class: "grow"}, el("div", {class: "name"}, c.name),
      el("div", {class: "sub"}, "oxirgi: " + fmtDay(c.last) + (c.avg_gap ? ` · har ${fmt(c.avg_gap)} kunda` : ""))),
    el("div", {class: "end col"}, el("span", {class: "cnt"}, c.count + " ta"),
      el("span", {class: "hint", style: "font-size:12px;font-weight:600"}, fmt(c.sum))));
}

function custView() {
  const H = S.cu;
  if (H.data === null && !H.loading) { H.loading = true; setTimeout(() => loadCust(false), 0); }
  const q = H.q.trim().toLowerCase();
  const rows = H.data ? H.data.rows.filter(r => !q || r.name.toLowerCase().includes(q)) : null;
  const stat = (v, t) => el("div", {class: "stat"}, el("b", {}, v), el("span", {}, t));
  return [
    el("div", {class: "card"},
      el("div", {class: "seg two"}, PERIODS.map(([d, label]) =>
        el("button", {class: H.days === d ? "on" : "", onclick: () => { if (H.days !== d) { H.days = d; resetCust(); render(); } }}, label))),
      el("input", {"data-k": "cq", type: "search", placeholder: "Mijoz nomi bo'yicha qidiring...", value: H.q,
        style: "margin-top:8px", oninput: e => { H.q = e.target.value; render(); }})),
    H.data && !H.err ? el("div", {class: "stats"}, stat(H.data.clients, "mijoz"), stat(H.data.orders, "buyurtma"),
      stat(shortSum(H.data.sum), "summa")) : null,
    el("div", {class: "card"},
      el("h3", {}, "👥 Mijozlar · " + PERIOD_LONG[H.days]),
      H.data === null || (H.loading && !H.data) ? spinner("Hisoblanmoqda... (birinchi marta biroz kutish mumkin)") :
      H.err ? el("div", {class: "err"}, "⚠️ " + H.err, el("button", {class: "more", onclick: () => loadCust(true)}, "Qayta urinish")) :
      !rows.length ? el("div", {class: "empty"}, q ? "Mijoz topilmadi" : "Bu davrda buyurtma yo'q") :
      [el("div", {class: "list"}, rows.map(custRow)),
       H.data.truncated ? el("div", {class: "hint", style: "margin-top:10px"}, "ℹ️ Buyurtmalar juda ko'p — hisob oxirgi 20 000 tasi bo'yicha.") : null,
       el("button", {class: "more", disabled: H.loading, onclick: () => loadCust(true)}, H.loading ? "Yangilanmoqda..." : "↻ Yangilash")])
  ];
}

async function openCustomer(id) {
  S.cd = {id, data: null, err: null, loading: true};
  render(); window.scrollTo(0, 0);
  try { S.cd.data = await api("/api/customers/" + encodeURIComponent(id)); }
  catch (e) { S.cd.err = e.message; }
  S.cd.loading = false; render();
}

function chart(items) {
  const max = Math.max(1, ...items.map(i => i.count));
  return el("div", {class: "scrollx"}, el("div", {class: "chart", style: `min-width:${items.length * 34}px`}, items.map(i =>
    el("div", {class: "col"}, el("span", {class: "v"}, i.count ? String(i.count) : ""),
      el("div", {class: "track"}, el("div", {class: "fill", style: `height:${Math.round(i.count / max * 100)}%`})),
      el("span", {class: "l"}, i.label)))));
}


/* ---------- To'lov: mijoz qarzini to'lov hujjati bilan yopish ---------- */
async function payOpen() {
  const D = S.cd; D.pay = {loading: true, info: null, err: null, mode: "all", amount: "", doc: "cashin", rid: uuid(), busy: false, result: null};
  render();
  try { D.pay.info = await api("/api/debts/" + encodeURIComponent(D.id)); }
  catch (e) { D.pay.err = e.message; }
  D.pay.loading = false; render();
}
async function payDo() {
  const P = S.cd.pay; if (P.busy) return;
  const body = {agent_id: S.cd.id, doc_type: P.doc, request_id: P.rid};
  if (P.mode === "amount") { body.mode = "amount"; body.amount = String(P.amount).replace(/\s/g, "").replace(",", "."); }
  else body.mode = P.mode === "all" ? "all" : Number(P.mode);
  P.busy = true; P.err = null; render();
  try { P.result = await api("/api/debts/pay", {method: "POST", body}); P.rid = uuid(); }
  catch (e) { P.err = e.message; P.rid = uuid(); }
  P.busy = false; render();
}
function payCard() {
  const P = S.cd.pay;
  if (P.loading) return el("div", {class: "card"}, spinner());
  const card = (...k) => el("div", {class: "card"}, el("h3", {}, "💰 To'lov (qarzni yopish)"), ...k);
  if (P.err && !P.info) return card(el("div", {class: "err"}, "⚠️ " + P.err));
  if (P.result) {
    const r = P.result;
    return card(el("div", {class: "hint", style: r.live ? "color:var(--ok);font-weight:700" : ""}, r.live
        ? `✅ ${fmt(r.paid)} so'm yopildi (${r.docs.map(d => "№" + d.name).join(", ") || "—"})`
        : `🧪 Sinov rejimi (DEBT_LIVE=0): ${fmt(r.paid)} so'm yopilardi, ${r.planned} ta nakladnoy. Hujjat yaratilmadi.`),
      r.skipped.length ? el("div", {class: "hint"}, "O'tkazib yuborildi (allaqachon yopilgan): " + r.skipped.join(", ")) : null,
      r.unverified.length ? el("div", {class: "err"}, "⚠️ MoySklad'da tekshiring: " + r.unverified.join(", ")) : null,
      el("button", {class: "more", onclick: () => { S.cd.pay = null; render(); }}, "Yopish"));
  }
  const I = P.info;
  if (!I.count) return card(el("div", {class: "hint", style: "color:var(--ok);font-weight:700"}, "🎉 Yopilmagan nakladnoy yo'q."));
  const modes = [["1", "1 oy"], ["3", "3 oy"], ["6", "6 oy"], ["12", "1 yil"], ["all", "Hammasi"], ["amount", "Summa"]];
  return card(
    el("div", {class: "kv"}, el("span", {class: "hint"}, "Jami qarz"), el("b", {}, fmt(I.total) + " so'm · " + I.count + " ta")),
    I.ages.map(a => el("div", {class: "kv"}, el("span", {class: "hint"}, a.label + " (" + a.n + ")"), el("b", {}, fmt(a.sum)))),
    el("div", {class: "hint", style: "margin:8px 0 4px"}, "Qaysi qismini yopamiz? (eski nakladnoydan boshlab)"),
    el("div", {class: "seg"}, modes.map(([k, t]) => el("button", {class: P.mode === k ? "on" : "", onclick: () => { P.mode = k; render(); }}, t))),
    P.mode === "amount" ? el("input", {type: "text", inputmode: "decimal", placeholder: "Summa, so'm", value: P.amount,
      oninput: e => { P.amount = e.target.value; }, style: "width:100%;margin:6px 0"}) : null,
    el("div", {class: "seg two"}, [["cashin", "💵 Naqd"], ["paymentin", "🏦 Bank"]].map(([k, t]) =>
      el("button", {class: P.doc === k ? "on" : "", onclick: () => { P.doc = k; render(); }}, t))),
    I.live ? null : el("div", {class: "hint"}, "🧪 Sinov rejimi: hujjat yaratilmaydi, faqat hisoblanadi."),
    P.err ? el("div", {class: "err"}, "⚠️ " + P.err) : null,
    el("button", {class: "newbtn", disabled: P.busy, style: "margin-top:10px", onclick: payDo}, P.busy ? "Yuborilmoqda..." : "To'lovni yaratish ✓"));
}

function cdView() {
  const D = S.cd;
  const back = el("button", {class: "more back", onclick: () => { S.cd = null; render(); }}, "← Orqaga");
  if (D.loading) return [back, spinner()];
  if (D.err) return [back, el("div", {class: "err"}, "⚠️ " + D.err)];
  const d = D.data;
  const stat = (days, t) => el("div", {class: "stat"}, el("b", {}, d.periods[days].count + " ta"), el("span", {}, t),
    el("small", {}, shortSum(d.periods[days].sum)));
  const since = d.days_since_last;
  return [
    back,
    el("div", {class: "card"}, el("h3", {}, "👤 " + d.name),
      d.phone ? el("div", {class: "hint"}, d.phone) : null,
      el("div", {class: "kv"}, el("span", {class: "hint"}, "Oxirgi buyurtma"),
        el("b", {}, d.last ? fmtMoment(d.last) + (since != null ? ` (${since} kun oldin)` : "") : "—")),
      el("div", {class: "kv"}, el("span", {class: "hint"}, "O'rtacha oraliq"),
        el("b", {}, d.avg_gap ? `har ${fmt(d.avg_gap)} kunda` : "—"))),
    el("button", {class: "newbtn", onclick: () => newOrder({id: d.id, name: d.name})}, "＋ Shu mijozga zakaz yozish"),
    S.role === "worker" ? null : (D.pay ? payCard() : el("button", {class: "more", style: "margin-bottom:14px", onclick: payOpen}, "💰 To'lov (qarzni yopish)")),
    el("div", {class: "stats"}, stat(7, "hafta"), stat(30, "oy"), stat(365, "yil")),
    el("div", {class: "card"}, el("h3", {}, "📅 Haftalar bo'yicha (oxirgi 8 hafta)"), chart(d.weekly)),
    el("div", {class: "card"}, el("h3", {}, "🗓️ Oylar bo'yicha (oxirgi 12 oy)"), chart(d.monthly),
      d.truncated ? el("div", {class: "hint", style: "margin-top:8px"}, "ℹ️ Ma'lumot to'liq bo'lmasligi mumkin.") : null),
    el("div", {class: "card"}, el("h3", {}, "🧾 Oxirgi buyurtmalar"),
      d.recent.length ? el("div", {class: "list"}, d.recent.map(r => el("div", {class: "row", onclick: () => openOrder(r.id)},
        el("div", {class: "grow"}, el("div", {class: "name"}, "№ " + r.name), el("div", {class: "sub"}, fmtMoment(r.moment))),
        el("div", {class: "end"}, r.sum ? fmt(r.sum) : "")))) : el("div", {class: "empty"}, "Oxirgi yilda buyurtma yo'q"))
  ];
}


