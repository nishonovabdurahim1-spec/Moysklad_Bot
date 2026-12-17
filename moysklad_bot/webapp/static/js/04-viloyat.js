/* 04-viloyat.js — Viloyat: yuk xati → nakladnoy, tovar/narx lug'ati.
   Mini App bir nechta oddiy <script> fayliga bo'lingan: hammasi index.html dagi tartibda yuklanadi va umumiy o'zgaruvchilarni (S, tg, el, render...) bo'lishadi. */
"use strict";
/* ---------- Viloyat: yuk xati → nakladnoy, tovar/narx lug'ati ---------- */
const vlKey = s => (s || "").toLowerCase().replace(/ё/g, "е").replace(/,/g, ".").replace(/[^\p{L}\p{N}.\s]/gu, " ").replace(/\s+/g, " ").trim();
async function vlLoad() {
  try { const r = await api("/api/viloyat"); S.vl.list = r.items; S.vl.branches = r.branches; S.vl.ptype = r.price_type; } catch (e) { S.vl.err = e.message; S.vl.list = S.vl.list || []; }
  render();
}
const vlCheck = debounce(async () => {
  const V = S.vl, text = V.text, my = ++V.tok;
  if (!text.trim() || !V.branch.trim()) { V.res = null; V.busy = false; return render(); }
  V.busy = true;
  try {
    const r = await api("/api/viloyat/parse", {method: "POST", body: {branch: V.branch, text, picks: V.picks, groups: V.groups, agent_id: V.agentId}});
    if (my !== V.tok) return;
    V.res = r; if (r.agent) V.agentId = r.agent.id;
  } catch (e) { if (my === V.tok) toast(e.message); }
  if (my === V.tok) { V.busy = false; render(); }
}, 400);
const vlRedo = () => { S.vl.tok++; vlCheck(); };

/* --- yuk xat RASMI: filial, sana va qatorlarni o'zi to'ldiradi (tekshirish sizda) --- */
const vlFile = document.createElement("input");
vlFile.type = "file"; vlFile.accept = "image/*";
vlFile.onchange = () => { const f = vlFile.files[0]; vlFile.value = ""; if (f) vlPhoto(f); };
const shrinkImage = (file, max) => new Promise((res, rej) => {
  const img = new Image(), url = URL.createObjectURL(file);
  img.onload = () => {
    const k = Math.min(1, max / Math.max(img.width, img.height)), c = document.createElement("canvas");
    c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    URL.revokeObjectURL(url);
    res({data: c.toDataURL("image/jpeg", 0.85).split(",")[1], type: "image/jpeg"});
  };
  img.onerror = () => { URL.revokeObjectURL(url); rej(new Error("Rasmni o'qib bo'lmadi.")); };
  img.src = url;
});
async function vlPhoto(file) {
  const V = S.vl; if (V.reading) return;
  V.reading = true; V.photoWarn = []; V.photoInfo = ""; render();
  try {
    const img = await shrinkImage(file, 1600);
    const r = await api("/api/viloyat/read", {method: "POST", body: {image: img.data, media_type: img.type}});
    if (r.branch) { V.branch = r.branch; V.agentId = ""; }
    V.text = r.text; if (r.date) V.date = r.date;
    V.photoWarn = r.warnings || []; V.photoUrl = "data:image/jpeg;base64," + img.data; V.photoBig = false;
    V.photoInfo = "📷 Rasmdan o'qildi: " + r.rows.length + " qator" + (r.grand_total ? " · yuk xatdagi jami: " + fmt(r.grand_total) : "") + ". Tekshirib chiqing.";
    vlRedo();
  } catch (e) { toast(e.message); }
  V.reading = false; render();
}
const vlReady = () => S.vl.res && S.vl.res.agent && S.vl.res.lines.length && S.vl.res.lines.every(l => l.status === "ok");
async function vlCreate() {
  const V = S.vl; if (!vlReady() || V.busy) return;
  if ((V.photoWarn || []).length && !(await confirmAsk("Yuk xat rasmini o'qishda " + V.photoWarn.length + " ta nomuvofiqlik topilgan edi. Qatorlar va sonlarni rasm bilan solishtirdingizmi? Baribir yaratilsinmi?"))) return;
  V.busy = true; V.tok++; render();
  const hm = new Date(Date.now() + 5 * 3600e3).toISOString().slice(11, 16), done = [];
  try {
    for (const g of ["vil", "kond"]) {
      const lines = V.res.lines.filter(l => l.grp === g); if (!lines.length) continue;
      const merged = {};
      lines.flatMap(l => l.products).forEach(p => { const k = p.id + "|" + p.price; if (merged[k]) merged[k].quantity += p.qty; else merged[k] = {product_id: p.id, quantity: p.qty, price: p.price}; });
      const d = await api("/api/documents", {method: "POST", body: {
        request_id: V.rid.slice(0, 31) + (g === "kond" ? "k" : "v"), direction: "demand", viloyat: true, vgroup: g,
        organization_id: S.orgId || "", store_id: S.storeId || "", counterparty_id: V.res.agent.id, counterparty_name: V.res.agent.name, comment: "",
        moment: V.date ? V.date + "T" + hm : null, items: Object.values(merged)}});
      done.push({id: d.id, name: d.name, agent: V.res.agent.name, sum: V.res.totals[g], n: lines.length, grp: g});
    }
    V.log.unshift(...done.reverse());
    V.text = ""; V.res = null; V.picks = {}; V.groups = {}; V.rid = uuid();
    if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred("success");
  } catch (e) { toast(e.message + (done.length ? " (bittasi yaratilgan — qayta bosing, takrorlanmaydi)" : "")); }
  V.busy = false; render();
}
const vlFind = debounce(async () => {
  const q = S.vl.q2 || ""; if (q.trim().length < 2) { S.vl.found = []; return render(); }
  try { S.vl.found = await api("/api/products?q=" + encodeURIComponent(q.trim())); } catch (_) { S.vl.found = []; }
  render();
}, 300);
async function vlSave() {
  const e = S.vl.sel; if (!e || S.vl.busy) return;
  S.vl.busy = true; render();
  try {
    await api("/api/viloyat/items", {method: "POST", body: {alias: e.alias, old: e.old || "", product: e.product, per: e.per, price: e.price, note: e.note, grp: e.grp}});
    let nxt = null;
    if (S.vl.flt === "empty" && (e.product || "").trim()) {        // «Yozilmagan» rejimida — keyingisiga o'tamiz
      const q = vlKey(S.vl.q), rest = S.vl.list.filter(x => !x.product && x.alias !== (e.old || e.alias) && (!q || vlKey(x.alias).includes(q)));
      const i = rest.findIndex(x => x.alias.toLowerCase() > (e.old || e.alias).toLowerCase());
      nxt = rest[i >= 0 ? i : 0] || null;
    }
    S.vl.sel = null; S.vl.chk = null; await vlLoad(); vlRedo();
    if (nxt) { const f = S.vl.list.find(x => x.alias === nxt.alias); if (f) S.vl.sel = {...f, old: f.alias, price: f.price == null ? "" : f.price, note: f.note || ""}; S.vl.found = []; S.vl.q2 = ""; window.scrollTo(0, 0); }
  } catch (x) { toast(x.message); }
  S.vl.busy = false; render();
}
async function vlDelete() {
  const e = S.vl.sel; if (!e || !confirm("«" + e.alias + "» o'chirilsinmi?")) return;
  try { await api("/api/viloyat/items?alias=" + encodeURIComponent(e.old || e.alias), {method: "DELETE"}); S.vl.sel = null; await vlLoad(); } catch (x) { toast(x.message); }
}
async function vlChecks() {
  S.vl.checking = true; render();
  try { const r = (await api("/api/viloyat/check")).items; S.vl.chk = Object.fromEntries(r.map(i => [i.alias, i])); } catch (e) { toast(e.message); }
  S.vl.checking = false; render();
}
async function vlFix(it, name) {      // taklif qilingan MoySklad nomiga almashtirish
  try { await api("/api/viloyat/items", {method: "POST", body: {alias: it.alias, product: name, per: it.per, price: it.price, note: it.note}}); await vlLoad(); S.vl.chk && (S.vl.chk[it.alias] = {...S.vl.chk[it.alias], ok: true}); render(); } catch (e) { toast(e.message); }
}
const vlFindAg = debounce(async () => {
  const q = S.vl.q3 || ""; if (q.trim().length < 2) { S.vl.foundAg = []; return render(); }
  try { S.vl.foundAg = await api("/api/counterparties?q=" + encodeURIComponent(q.trim())); } catch (_) { S.vl.foundAg = []; }
  render();
}, 300);
async function vlBranchSave() {
  const b = S.vl.bsel; if (!b || !b.alias.trim()) return toast("Filial nomini yozing");
  try { await api("/api/viloyat/branches", {method: "POST", body: {alias: b.alias, old: b.old || "", agent: b.agent}}); S.vl.bsel = null; await vlLoad(); } catch (e) { toast(e.message); }
}
async function vlBranchDel() {
  const b = S.vl.bsel; if (!b || !b.old || !confirm("«" + b.old + "» o'chirilsinmi?")) return;
  try { await api("/api/viloyat/branches?alias=" + encodeURIComponent(b.old), {method: "DELETE"}); S.vl.bsel = null; await vlLoad(); } catch (e) { toast(e.message); }
}
function vlRecent(a) {
  try { const r = JSON.parse(localStorage.getItem("vl_recent") || "[]").filter(x => x !== a); r.unshift(a); localStorage.setItem("vl_recent", JSON.stringify(r.slice(0, 8))); } catch (_) {}
}
function vlBranchChips() {      // yozilgan matnga mos filiallar; bo'sh bo'lsa — oxirgi ishlatilganlar
  const V = S.vl, q = vlKey(V.branch);
  if (q) { const m = V.branches.filter(b => vlKey(b.alias).includes(q)); return m.length === 1 && vlKey(m[0].alias) === q ? m : m.slice(0, 12); }
  let rec = []; try { rec = JSON.parse(localStorage.getItem("vl_recent") || "[]"); } catch (_) {}
  const got = rec.map(a => V.branches.find(b => b.alias === a)).filter(Boolean);
  return got.length ? got : V.branches.slice(0, 9);
}
function vilView() {
  const V = S.vl;
  const tabs = [["new", "🧾 Nakladnoy"], ["items", "📦 Tovarlar"], ["br", "🏢 Filiallar"]];
  const W = S.role === "worker";
  const head = [
    el("div", {style: "display:flex;align-items:center;gap:8px;margin:0 0 10px"},
      W ? null : el("button", {class: "ghost", style: "margin:0;width:auto;padding:8px 14px", onclick: () => { V.open = false; render(); }}, "‹ Orqaga"),
      el("div", {style: "font-weight:800;font-size:18px"}, "🚚 Viloyat"),
      W ? null : el("div", {class: "hint", style: "margin-left:auto"}, "narx: " + (V.ptype || "Вилоят"))),
    W ? null : el("div", {class: "seg", style: "margin-bottom:10px"}, tabs.map(([k, t]) => el("button", {class: V.tab === k ? "on" : "", onclick: () => { V.tab = k; V.sel = null; V.bsel = null; render(); }}, t)))];
  if (V.list === null) return [...head, el("div", {class: "card"}, spinner())];
  if (W) V.tab = "new";                                  // ishchi: lug'at va filiallarni o'zgartira olmaydi
  if (V.tab === "items") return [...head, ...vilItems()];
  if (V.tab === "br") return [...head, ...vilBranches()];
  const R = V.res, out = [...head];
  out.push(el("div", {class: "card"},
    el("div", {class: "hint"}, "Filial (viloyat)"),
    el("input", {"data-k": "vlbranch", placeholder: "Filialni yozing yoki tanlang...", value: V.branch, style: "width:100%;box-sizing:border-box",
      oninput: e => { V.branch = e.target.value; V.agentId = ""; vlRedo(); }}),
    el("div", {class: "scrollx", style: "display:flex;gap:6px;margin-top:8px"}, vlBranchChips().map(b =>
      el("button", {class: "more", style: "margin:0;padding:6px 12px;width:auto;white-space:nowrap;font-size:13px" + (vlKey(V.branch) === vlKey(b.alias) ? ";background:var(--coral);color:#fff" : ""),
        onclick: () => { V.branch = b.alias; V.agentId = ""; vlRecent(b.alias); vlRedo(); render(); }}, b.alias))),
    R && R.agent ? el("div", {class: "hint", style: "margin-top:8px"}, "✅ Kontragent: ", el("b", {}, R.agent.name), R.agent.price_type ? " · " + R.agent.price_type : "") : null,
    R && !R.agent && V.branch.trim() ? (R.agents.length ? el("select", {style: "margin-top:8px;width:100%", onchange: e => { V.agentId = e.target.value; vlRedo(); }},
      el("option", {value: ""}, "Kontragentni tanlang..."), R.agents.map(a => el("option", {value: a.id}, a.name)))
      : el("div", {class: "err", style: "margin-top:8px"}, "⚠️ MoySklad'da bu kontragent topilmadi — «Filiallar» bo'limida nomini yozing")) : null,
    el("div", {class: "hint", style: "margin-top:12px"}, "Yuk xati (har qatorga bittadan: nom + son)"),
    el("button", {class: "more", disabled: !!V.reading, style: "margin:8px 0 0;width:100%", onclick: () => vlFile.click()},
      V.reading ? "⏳ Rasm o'qilmoqda..." : "📷 Yuk xat rasmini yuklash"),
    V.photoInfo ? el("div", {class: "hint", style: "margin-top:6px"}, V.photoInfo) : null,
    V.photoUrl ? el("img", {src: V.photoUrl, alt: "Yuk xat", title: "Kattalashtirish / kichraytirish",
      style: V.photoBig ? "width:100%;margin-top:8px;border-radius:12px" : "max-height:150px;max-width:100%;margin-top:8px;border-radius:12px;cursor:zoom-in",
      onclick: () => { V.photoBig = !V.photoBig; render(); }}) : null,
    (V.photoWarn || []).map(w => el("div", {class: "err", style: "margin-top:6px"}, "⚠️ " + w)),
    el("textarea", {rows: 6, "data-k": "vltext", placeholder: "СМЕС ВАН 20\nСМЕС ШОК 10\nШАРИК 6\nНОН СР 2", style: "width:100%;box-sizing:border-box",
      oninput: e => { V.text = e.target.value; V.photoWarn = []; vlRedo(); }}, V.text),
    el("div", {style: "display:flex;align-items:center;gap:8px;margin-top:8px"},
      el("div", {class: "hint"}, "Sana"),
      el("input", {type: "date", value: V.date, style: "flex:1", onchange: e => { V.date = e.target.value; render(); }}),
      V.date ? el("button", {class: "more", style: "margin:0;width:auto;padding:6px 12px", onclick: () => { V.date = ""; render(); }}, "bugun") : null)));
  if (V.busy && !R && V.text.trim()) out.push(el("div", {class: "card"}, spinner()));
  if (R) R.lines.forEach(l => {
    const bad = l.status !== "ok";
    out.push(el("div", {class: "card", style: "padding:12px" + (bad ? ";border:1px solid var(--coral)" : "")},
      el("div", {style: "display:flex;gap:8px;align-items:baseline"},
        el("div", {style: "font-weight:800;flex:1;min-width:0"}, (bad ? "⚠️ " : "") + (l.alias || l.raw)),
        l.alias ? el("button", {class: "more", style: "margin:0 8px 0 0;width:auto;padding:3px 10px;font-size:12px;white-space:nowrap" + (l.grp === "kond" ? ";background:#f3e5ff" : ""),
          onclick: () => { V.groups[l.raw] = l.grp === "kond" ? "vil" : "kond"; vlRedo(); }}, l.grp === "kond" ? "🍰 Konditor" : "🚚 Viloyat") : null,
        l.qty ? el("b", {}, "× " + l.qty) : null),
      l.error ? el("div", {class: "err", style: "margin-top:6px"}, l.error) : null,
      bad && l.candidates.length ? el("select", {style: "margin-top:8px;width:100%", onchange: e => { if (e.target.value) { V.picks[l.raw] = e.target.value; vlRedo(); } }},
        el("option", {value: ""}, "Qaysi tovar?"), l.candidates.map(c => el("option", {value: c.alias}, c.alias))) : null,
      l.products.map(p => el("div", {class: "sub", style: "margin-top:4px;display:flex;gap:8px"},
        el("div", {style: "flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"}, p.name),
        p.id ? el("div", {}, p.qty + " × " + fmt(p.price) + (p.src === "oddiy narx" ? " ⚠️" : "")) : null))));
  });
  if (R && R.lines.some(l => l.products.some(p => p.src === "oddiy narx")))
    out.push(el("div", {class: "card"}, el("div", {class: "hint"}, "⚠️ belgisi: «" + R.price_type + "» narxi topilmadi, oddiy sotuv narxi olindi. «Tovarlar» bo'limida narxni yozib qo'ying.")));
  if (V.log.length) out.push(el("div", {class: "card", style: "padding:12px"},
    el("div", {class: "hint", style: "margin-bottom:6px"}, "Yaratildi"),
    V.log.slice(0, 10).map(d => el("div", {class: "row", style: "cursor:pointer", onclick: () => openDoc("demand", d.id)},
      el("div", {class: "grow"}, el("div", {class: "name"}, (d.grp === "kond" ? "🍰 " : "✅ ") + d.agent), el("div", {class: "sub"}, d.n + " qator · " + fmt(d.sum) + " so'm")),
      el("div", {class: "end"}, "№" + d.name)))));
  if (R && R.totals.vil && R.totals.kond) out.push(el("div", {class: "card", style: "padding:12px"},
    el("div", {class: "hint"}, "Ikkita alohida nakladnoy bo'ladi:"),
    el("div", {class: "sub"}, "🚚 Viloyat — holat «Вилоят»: " + fmt(R.totals.vil) + " so'm"),
    el("div", {class: "sub"}, "🍰 Konditor — holat «Не оплачено»: " + fmt(R.totals.kond) + " so'm")));
  out.push(el("div", {style: "height:96px"}));
  if (R && R.lines.length) out.push(el("div", {class: "bar"}, el("div", {class: "dock"},
    el("div", {class: "sm"}, el("small", {}, R.lines.length + " qator" + (vlReady() ? "" : " · xato bor") + (R.totals.vil && R.totals.kond ? " · 2 nakladnoy" : "")),
      el("b", {id: "bartotal"}, fmt(R.total) + " so'm")),
    el("button", {disabled: V.busy || !vlReady(), onclick: vlCreate}, V.busy ? "Yaratilmoqda..." : (R.totals.vil && R.totals.kond ? "2 ta nakladnoy ✓" : "Nakladnoy ✓")))));
  return out;
}
function vilItems() {
  const V = S.vl;
  if (V.sel) {
    const e = V.sel, inp = (k, label, ph, mode) => el("div", {style: "margin-top:10px"}, el("div", {class: "hint"}, label),
      el("input", {inputmode: mode || "text", value: e[k] == null ? "" : e[k], placeholder: ph || "", style: "width:100%;box-sizing:border-box", oninput: ev => { e[k] = ev.target.value; }}));
    return [el("div", {class: "card"},
      el("div", {style: "font-weight:800"}, e.old ? "✏️ " + e.old : "＋ Yangi qisqa nom"),
      inp("alias", "Yuk xatidagi nom", "masalan: СМЕС ВАН"),
      el("div", {style: "margin-top:10px"}, el("div", {class: "hint"}, "MoySklad'dagi to'liq nom (bir nechta bo'lsa «;» bilan)"),
        el("input", {"data-k": "vlprod", value: e.product || "", style: "width:100%;box-sizing:border-box", oninput: ev => { e.product = ev.target.value; }})),
      el("div", {style: "margin-top:8px"}, el("input", {"data-k": "vlq2", placeholder: "🔍 MoySklad'dan qidirish...", value: V.q2 || "", style: "width:100%;box-sizing:border-box",
        oninput: ev => { V.q2 = ev.target.value; vlFind(); }}),
        V.found.length ? el("div", {style: "margin-top:6px"}, V.found.slice(0, 8).map(p => el("div", {class: "row", style: "cursor:pointer", onclick: () => {
          e.product = (e.product && e.product.trim() ? e.product.trim() + ";" : "") + p.name; if (!e.alias) e.alias = p.name; V.found = []; V.q2 = ""; render();
        }}, el("div", {class: "grow"}, el("div", {class: "name"}, p.name)), el("div", {class: "end"}, "＋")))) : null),
      !(e.product || "").trim() && e.hint ? el("button", {class: "more", style: "margin:8px 0 0;width:100%;text-align:left", onclick: () => { e.product = e.hint; render(); }}, "💡 Taklif: " + e.hint + "  (bosing)") : null,
      el("div", {class: "hint", style: "margin-top:10px"}, "Yuk xati doim BITTA nakladnoy: xatda konditor tovari (masalan «Чизкейк (12-шт.)») bo'lsa — hammasi 🍰 konditor («Не оплачено»), bo'lmasa — hammasi 🚚 viloyat."),
      inp("per", "1 birlik = necha dona (ШАРИК: 3, boshqalar: 1)", "1", "decimal"),
      inp("price", "Narx (bo'sh = MoySklad «" + (V.ptype || "Вилоят") + "» narxi)", "masalan 30000", "decimal"),
      inp("note", "Izoh", ""),
      el("div", {style: "display:flex;gap:8px;margin-top:14px"},
        el("button", {class: "more", style: "margin:0;flex:1", onclick: () => { V.sel = null; render(); }}, "Bekor"),
        e.old ? el("button", {class: "more", style: "margin:0;flex:1;color:var(--red,#c0392b)", onclick: vlDelete}, "O'chirish") : null,
        el("button", {class: "more", style: "margin:0;flex:1.4;background:var(--coral);color:#fff", disabled: V.busy, onclick: vlSave}, "Saqlash ✓")))];
  }
  const q = vlKey(V.q), nEmpty = V.list.filter(x => !x.product).length;
  const rows = V.list.filter(x => (V.flt !== "empty" || !x.product) && (!q || vlKey(x.alias).includes(q) || vlKey(x.product).includes(q)));
  const bad = V.chk ? Object.values(V.chk).filter(i => !i.ok).length : 0;
  return [
    el("div", {class: "card"},
      el("input", {"data-k": "vlq", placeholder: "🔍 Qidirish (nom yoki tovar)...", value: V.q, style: "width:100%;box-sizing:border-box", oninput: e => { V.q = e.target.value; render(); }}),
      el("button", {class: "more", style: "margin:8px 0 0;width:100%", onclick: () => { V.sel = {alias: "", product: "", per: 1, price: "", note: "", old: "", grp: "vil"}; V.found = []; V.q2 = ""; render(); }}, "＋ Yangi tovar qo'shish")),
    el("div", {class: "seg", style: "margin-bottom:10px"},
      el("button", {class: V.flt === "all" ? "on" : "", onclick: () => { V.flt = "all"; render(); }}, "Hammasi · " + V.list.length),
      el("button", {class: V.flt === "empty" ? "on" : "", onclick: () => { V.flt = "empty"; render(); }}, "✍️ Yozilmagan · " + nEmpty)),
    el("button", {class: "more", style: "margin:0 0 10px;width:100%", disabled: V.checking, onclick: vlChecks},
      V.checking ? "Tekshirilmoqda (bir necha soniya)..." : V.chk ? `🔍 Qayta tekshirish · ${bad} ta topilmadi` : "🔍 MoySklad nomlari bilan tekshirish"),
    el("div", {class: "card", style: "padding:6px 12px"},
      !rows.length ? el("div", {class: "hint", style: "padding:10px"}, "Hech narsa topilmadi.") :
      rows.slice(0, 150).map(x => { const c = V.chk && V.chk[x.alias]; return el("div", {style: "border-bottom:1px solid rgba(0,0,0,.06)"},
        el("div", {class: "row", style: "cursor:pointer;border:0", onclick: () => { V.sel = {...x, old: x.alias, price: x.price == null ? "" : x.price, note: x.note || ""}; V.found = []; V.q2 = ""; render(); window.scrollTo(0, 0); }},
          el("div", {class: "grow"}, el("div", {class: "name"}, (c ? (c.ok ? "✅ " : "⚠️ ") : x.product ? "" : "✍️ ") + (x.grp === "kond" ? "🍰 " : "") + x.alias),
            el("div", {class: "sub", style: x.product ? "" : "color:#d9622b"}, x.product ? x.product + (x.per !== 1 ? " · ×" + x.per : "") : "✍️ MoySklad nomi yozilmagan" + (x.hint ? " · 💡 " + x.hint : ""))),
          el("div", {class: "end"}, x.price != null ? fmt(x.price) : "—")),
        c && !c.ok ? el("div", {style: "padding:0 0 10px"},
          el("div", {class: "err", style: "font-size:13px"}, c.suggestions.length ? "MoySklad'da shunday nom yo'q. Qaysi biri?" : "MoySklad'da topilmadi (arxivda bo'lishi mumkin)"),
          el("div", {style: "display:flex;flex-wrap:wrap;gap:6px;margin-top:6px"}, c.suggestions.map(n =>
            el("button", {class: "more", style: "margin:0;width:auto;padding:6px 12px;font-size:13px", onclick: () => vlFix(x, n)}, n)))) : null); })),
    rows.length > 150 ? el("div", {class: "hint", style: "text-align:center;margin:8px"}, "Birinchi 150 ta ko'rsatildi — qidiruvdan foydalaning") : null,
  ].filter(Boolean);
}
function vilBranches() {
  const V = S.vl;
  if (V.bsel) {
    const b = V.bsel;
    return [el("div", {class: "card"},
      el("div", {style: "font-weight:800"}, b.old ? "✏️ " + b.old : "＋ Yangi filial"),
      el("div", {style: "margin-top:10px"}, el("div", {class: "hint"}, "Yuk xatidagi nom"), el("input", {value: b.alias, style: "width:100%;box-sizing:border-box", oninput: e => { b.alias = e.target.value; }})),
      el("div", {style: "margin-top:10px"}, el("div", {class: "hint"}, "MoySklad'dagi kontragent nomi (bo'sh = shu nom bo'yicha qidiriladi)"),
        el("input", {"data-k": "vlbag", value: b.agent || "", placeholder: "masalan: Зомин филиал", style: "width:100%;box-sizing:border-box", oninput: e => { b.agent = e.target.value; }})),
      el("div", {style: "margin-top:8px"}, el("input", {"data-k": "vlbf", placeholder: "🔍 MoySklad'dan kontragent qidirish...", value: V.q3 || "", style: "width:100%;box-sizing:border-box",
        oninput: ev => { V.q3 = ev.target.value; vlFindAg(); }}),
        (V.foundAg || []).length ? el("div", {style: "margin-top:6px"}, V.foundAg.map(c => el("div", {class: "row", style: "cursor:pointer", onclick: () => {
          b.agent = c.name; if (!b.alias) b.alias = c.name; V.foundAg = []; V.q3 = ""; render();
        }}, el("div", {class: "grow"}, el("div", {class: "name"}, c.name)), el("div", {class: "end"}, "✓")))) : null),
      el("div", {style: "display:flex;gap:8px;margin-top:14px"},
        el("button", {class: "more", style: "margin:0;flex:1", onclick: () => { V.bsel = null; render(); }}, "Bekor"),
        b.old ? el("button", {class: "more", style: "margin:0;flex:1;color:var(--red,#c0392b)", onclick: vlBranchDel}, "O'chirish") : null,
        el("button", {class: "more", style: "margin:0;flex:1.4;background:var(--coral);color:#fff", onclick: vlBranchSave}, "Saqlash ✓")))];
  }
  const q = vlKey(V.bq), nEmpty = V.branches.filter(b => !b.agent).length;
  const rows = V.branches.filter(b => (V.bflt !== "empty" || !b.agent) && (!q || vlKey(b.alias).includes(q) || vlKey(b.agent).includes(q)));
  return [
    el("div", {class: "card"},
      el("input", {"data-k": "vlbq", placeholder: "🔍 Filialni qidirish...", value: V.bq, style: "width:100%;box-sizing:border-box", oninput: e => { V.bq = e.target.value; render(); }}),
      el("button", {class: "more", style: "margin:8px 0 0;width:100%", onclick: () => { V.bsel = {alias: "", agent: "", old: ""}; render(); }}, "＋ Yangi filial")),
    el("div", {class: "seg", style: "margin-bottom:10px"},
      el("button", {class: V.bflt === "all" ? "on" : "", onclick: () => { V.bflt = "all"; render(); }}, "Hammasi · " + V.branches.length),
      el("button", {class: V.bflt === "empty" ? "on" : "", onclick: () => { V.bflt = "empty"; render(); }}, "✍️ Yozilmagan · " + nEmpty)),
    el("div", {class: "card", style: "padding:6px 12px"}, rows.slice(0, 120).map(b => el("div", {class: "row", style: "cursor:pointer", onclick: () => { V.bsel = {...b, old: b.alias}; render(); }},
      el("div", {class: "grow"}, el("div", {class: "name"}, b.alias), el("div", {class: "sub", style: b.agent ? "" : "color:#d9622b"}, b.agent || "✍️ MoySklad nomi yozilmagan (nomi bo'yicha qidiriladi)")), el("div", {class: "end"}, "›")))),
    rows.length > 120 ? el("div", {class: "hint", style: "text-align:center;margin:8px"}, "Birinchi 120 ta ko'rsatildi — qidiruvdan foydalaning") : null].filter(Boolean);
}

