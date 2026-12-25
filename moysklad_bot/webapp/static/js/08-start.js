/* 08-start.js — Ishga tushirish (oxirida yuklanadi).
   Mini App bir nechta oddiy <script> fayliga bo'lingan: hammasi index.html dagi tartibda yuklanadi va umumiy o'zgaruvchilarni (S, tg, el, render...) bo'lishadi. */
"use strict";
/* ---------- ishga tushirish ---------- */
(async function init() {
  if (!tg || !tg.initData) {
    Intro.finish();
    $app.replaceChildren(el("div", {class: "center"}, "Bu ilovani Telegram ichida, botdagi «📱 Ilova» tugmasi orqali oching."));
    return;
  }
  let boot, bootErr;
  const loading = api("/api/bootstrap").then(b => { boot = b; }, e => { bootErr = e; });
  await Intro.minDone;                           // animatsiya kamida shuncha vaqt ko'rinadi (yoki «O'tkazib yuborish»)
  if (!boot && !bootErr) Intro.waiting && Intro.waiting();
  await loading;                                 // ma'lumot hali kelmagan bo'lsa — progress bilan kutiladi
  if (bootErr) {
    const retry = el("button", {class: "more", style: "margin-top:12px", onclick: () => location.reload()}, "🔄 Qayta urinish");
    $app.replaceChildren(el("div", {class: "center"}, "⚠️ " + bootErr.message, el("br"), retry));
    Intro.finish();
    return;
  }
  S.boot = boot;
  S.role = boot.role || "admin";                 // «worker» — faqat Viloyat yozadi, qolganini ko'radi (o'zgartira olmaydi)
  if (S.role === "admin") S.tab = "home";      // rahbar: Bosh sahifa — kun holati va ishlar tartibda
  if (S.role === "worker") { S.vl.open = true; S.zv = "dem"; vlLoad(); document.body.classList.add("worker"); }
  if (S.role === "sklad") {                      // skladchi: faqat «Sanash» (o'z ombori, o'z guruhi) va «Abarot»
    S.tab = "stock"; S.stockMode = "count"; document.body.classList.add("sklad");
    if (boot.stores.length === 1) S.stockStore = boot.stores[0].id;
  }
  const cs = Cache.get("ship"), co = Cache.get("ord");      // eski ro'yxatlar darrov; goTab/ordView ularni fonda yangilaydi
  if (cs) Object.assign(S.ship, cs);
  if (co) Object.assign(S.ord, co);
  S.orgId = S.boot.organization_id; S.storeId = S.boot.store_id;
  applyPaymentDefault();
  render();
  Intro.finish();
  if (S.role === "admin") api("/api/summary").then(sum => { S.ship.sum = sum; render(); }).catch(() => {});   // «Zakaz» tabidagi kutayotganlar soni
  const deep = new URLSearchParams(location.search).get("order");                    // Telegram xabaridagi «Ilovada ochish»
  if (deep) openOrder(deep);
})();
