/* 07-intro.js — Kirish animatsiyasi.
   Mini App bir nechta oddiy <script> fayliga bo'lingan: hammasi index.html dagi tartibda yuklanadi va umumiy o'zgaruvchilarni (S, tg, el, render...) bo'lishadi. */
"use strict";
/* ---------- INTRO: kirish animatsiyasi (yuklanish paytini bezaydi) ---------- */
const Intro = (() => {
  const root = document.getElementById("intro");
  if (!root) return {minDone: Promise.resolve(), progress() {}, finish() {}, skipped: false};
  // Eslatma: "animatsiyani kamaytirish" (Windows/brauzer sozlamasi) bu yerda ATAYLAB hisobga olinmaydi — aks holda
  // Windows'da animatsiyalar o'chirilgan bo'lsa, intro umuman ko'rinmay qolardi. Baribir «O'tkazib yuborish» tugmasi bor.
  // To'liq intro kuniga BIR marta; qolgan ochilishlarda qisqa (~1.3 s) variant — kutish uzayib ketmasin.
  const today = new Date().toISOString().slice(0, 10);
  let fast = false;
  try { fast = localStorage.getItem("ms_intro_day") === today; localStorage.setItem("ms_intro_day", today); } catch (e) { /* ruxsat yo'q — to'liq intro */ }
  if (fast) root.classList.add("fast");
  const MIN_MS = fast ? 1300 : 3000;        // animatsiya to'liq ko'rinib o'tishi uchun eng kam vaqt
  const word = root.querySelector(".in-word");
  "MoySklad".split("").forEach((ch, i) => { const sp = document.createElement("span"); sp.textContent = ch; sp.style.animationDelay = (fast ? .3 + i * .04 : 1.45 + i * 0.07) + "s"; word.appendChild(sp); });
  word.appendChild(document.createElement("i"));
  const bar = document.getElementById("introbar"), msg = document.getElementById("intromsg"), skipBtn = document.getElementById("introskip");
  const state = {skipped: false, done: false}, t0 = performance.now();
  let release; const minDone = new Promise(r => { release = r; });
  setTimeout(release, MIN_MS);
  skipBtn.addEventListener("click", () => { state.skipped = true; skipBtn.style.display = "none"; release(); });

  // --- zarrachalar: yulduzlar + «karobkalar» markazga oqib keladi, logotip chiqqanda uchqun sachraydi ---
  const cv = document.getElementById("introfx"), ctx = cv.getContext("2d");
  let W = 0, H = 0, dpr = 1, raf = 0;
  const rnd = (a, b) => a + Math.random() * (b - a);
  // zarracha ranglari — tanlangan mavzudan. Faqat hex qiymatli o'zgaruvchilar (canvas color-mix/var ni tushunmaydi)
  const cssv = (n, d) => { const v = getComputedStyle(document.documentElement).getPropertyValue(n).trim(); return /^#[0-9a-f]{6}$/i.test(v) ? v : d; };
  const COLORS = [cssv("--coral", "#FF7A3D"), cssv("--coral", "#FF7A3D"), cssv("--vio", "#8F7BFF"), "#FFFFFF", cssv("--vio", "#B7A9FF")];
  let stars = [], boxes = [], sparks = [], burst = false;
  function size() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = root.clientWidth; H = root.clientHeight;
    cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  function seed() {
    stars = Array.from({length: 90}, () => ({x: rnd(0, W), y: rnd(0, H), r: rnd(.4, 1.6), p: rnd(0, 6.28), s: rnd(.8, 2.4)}));
    boxes = Array.from({length: 34}, (_, i) => {
      const a = rnd(0, 6.283), d = Math.hypot(W, H) * .6;
      return {sx: W / 2 + Math.cos(a) * d, sy: H / 2 + Math.sin(a) * d, c: COLORS[i % 4], w: rnd(6, 13), rot: rnd(0, 6.28),
              spin: rnd(-4, 4), delay: rnd(0, .75), dur: rnd(.7, .95), bend: rnd(-.5, .5)};
    });
  }
  function explode() {
    burst = true;
    const cx = W / 2, cy = H / 2 - 26;
    sparks = Array.from({length: 54}, () => { const a = rnd(0, 6.283), v = rnd(90, 320);
      return {x: cx, y: cy, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 40, life: rnd(.7, 1.4), age: 0, c: COLORS[(Math.random() * 5) | 0], r: rnd(1.5, 3.4)}; });
  }
  let last = performance.now();
  function frame(now) {
    const t = (now - t0) / 1000 * (fast ? 2.2 : 1), dt = Math.min(.05, (now - last) / 1000); last = now;
    ctx.clearRect(0, 0, W, H);
    for (const s of stars) {                                   // miltillovchi yulduzlar
      ctx.globalAlpha = .25 + .75 * Math.abs(Math.sin(t * s.s + s.p));
      ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(s.x, s.y, s.r, 0, 6.283); ctx.fill();
    }
    const cx = W / 2, cy = H / 2 - 26;
    for (const b of boxes) {                                   // karobkalar markazga (logotipga) tortiladi
      const k = (t - b.delay) / b.dur; if (k <= 0 || k >= 1) continue;
      const e = k * k * (3 - 2 * k), mx = (b.sx + cx) / 2 + (b.sy - cy) * b.bend, my = (b.sy + cy) / 2 - (b.sx - cx) * b.bend;
      const x = (1 - e) * (1 - e) * b.sx + 2 * (1 - e) * e * mx + e * e * cx, y = (1 - e) * (1 - e) * b.sy + 2 * (1 - e) * e * my + e * e * cy;
      ctx.save(); ctx.translate(x, y); ctx.rotate(b.rot + b.spin * t); ctx.globalAlpha = Math.min(1, k * 3) * (1 - e * .6);
      ctx.fillStyle = b.c; const w = b.w * (1 - e * .55); ctx.fillRect(-w / 2, -w / 2, w, w); ctx.restore();
    }
    if (!burst && t > 1.0) explode();
    for (const p of sparks) {                                  // uchqunlar
      p.age += dt; if (p.age > p.life) continue;
      p.vy += 260 * dt; p.x += p.vx * dt; p.y += p.vy * dt; p.vx *= .985;
      ctx.globalAlpha = 1 - p.age / p.life; ctx.fillStyle = p.c; ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, 6.283); ctx.fill();
    }
    ctx.globalAlpha = 1;
    if (!state.done) raf = requestAnimationFrame(frame);
  }
  size(); seed();
  window.addEventListener("resize", () => { size(); seed(); });
  raf = requestAnimationFrame(frame);

  return {
    minDone, state,
    progress(p) { bar.style.width = Math.round(p * 100) + "%"; },
    waiting() { msg.style.opacity = 1; },
    finish() {
      if (state.done) return; state.done = true;
      bar.style.width = "100%"; msg.textContent = "Tayyor ✓";
      root.classList.add("out");
      setTimeout(() => { cancelAnimationFrame(raf); root.remove(); }, 650);
    },
  };
})();
// Haqiqiy yuklanishga mos progress: 0 -> 85% sekin o'sadi, ma'lumot kelganda 100%
(() => { let p = .08; const id = setInterval(() => { if (Intro.state && Intro.state.done) { clearInterval(id); return; } p += (0.85 - p) * .06; Intro.progress(p); }, 120); })();

