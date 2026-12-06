// แอป "1%" — เก่งขึ้นวันละนิด
// ข้อมูลทั้งหมดเก็บในเครื่อง (localStorage) · บทเรียนสร้างโดย Claude ผ่าน /api/one/lesson

const TOPICS = [
  { id: "trading", emo: "📈", name: "อ่านกราฟ & เทรด", desc: "แท่งเทียน แนวรับแนวต้าน อินดิเคเตอร์ การจัดการความเสี่ยง" },
  { id: "invest", emo: "💰", name: "การเงิน & ลงทุน", desc: "ดอกเบี้ยทบต้น การกระจายความเสี่ยง งบการเงิน ภาษี" },
  { id: "english", emo: "🇬🇧", name: "ภาษาอังกฤษ", desc: "คำศัพท์ สำนวน ไวยากรณ์ที่ใช้จริง" },
  { id: "coding", emo: "💻", name: "เขียนโปรแกรม", desc: "JavaScript/Python แนวคิดพื้นฐานถึงขั้นสูง" },
  { id: "psych", emo: "🧠", name: "จิตวิทยา & อคติทางความคิด", desc: "bias การตัดสินใจ พฤติกรรมมนุษย์" },
  { id: "logic", emo: "🧩", name: "ตรรกะ & การคิดเชิงวิพากษ์", desc: "เหตุผลวิบัติ การโต้แย้ง ความน่าจะเป็น" },
  { id: "math", emo: "🔢", name: "คณิตคิดเร็ว & สถิติ", desc: "คิดในใจ เปอร์เซ็นต์ สถิติในชีวิตจริง" },
  { id: "history", emo: "🏛️", name: "ประวัติศาสตร์โลก", desc: "เหตุการณ์สำคัญและบทเรียนจากอดีต" },
  { id: "science", emo: "🔬", name: "วิทยาศาสตร์รอบตัว", desc: "ฟิสิกส์ เคมี ชีววิทยา ในชีวิตประจำวัน" },
  { id: "health", emo: "💪", name: "สุขภาพ & การนอน", desc: "โภชนาการ การออกกำลังกาย การพักผ่อน (อิงหลักฐาน)" },
  { id: "comm", emo: "🗣️", name: "การสื่อสาร & เจรจาต่อรอง", desc: "การฟัง การโน้มน้าว การต่อรอง" },
  { id: "productivity", emo: "⏱️", name: "ประสิทธิภาพการทำงาน", desc: "การจัดการเวลา สมาธิ นิสัย" },
  { id: "business", emo: "🏪", name: "ธุรกิจ & การตลาด", desc: "โมเดลธุรกิจ การตลาด กลยุทธ์" },
  { id: "ai", emo: "🤖", name: "AI & เทคโนโลยี", desc: "AI ทำงานยังไง ใช้ให้เก่ง ข้อจำกัด" },
  { id: "economy", emo: "🌍", name: "เศรษฐศาสตร์", desc: "เงินเฟ้อ ดอกเบี้ย วัฏจักรเศรษฐกิจ" },
  { id: "crypto", emo: "₿", name: "บล็อกเชน & คริปโต", desc: "กลไกเบื้องหลัง ความปลอดภัย tokenomics" },
];
const KEY = "onepercent.v1";
const BOXES = [1, 3, 7, 14, 30]; // ช่วงวันทบทวน (spaced repetition)
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ---------- วันที่ (เวลาเครื่องผู้ใช้) ----------
const ymd = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const addDays = (s, n) => { const d = new Date(s + "T00:00:00"); d.setDate(d.getDate() + n); return ymd(d); };
const daysBetween = (a, b) => Math.round((new Date(b + "T00:00:00") - new Date(a + "T00:00:00")) / 864e5);

// ---------- state ----------
function load() {
  try { const s = JSON.parse(localStorage.getItem(KEY)); if (s) return s; } catch {}
  return { index: 100, startDate: null, streak: 0, lastDate: null, levels: {}, concepts: {}, reviews: [], history: [], today: null };
}
let S = load();
const save = () => localStorage.setItem(KEY, JSON.stringify(S));
const topicById = (id) => TOPICS.find((t) => t.id === id) || TOPICS[0];
const levelOf = (id) => S.levels[id] || 1;

function pickTopic(exclude) {
  // สุ่มแบบถ่วงน้ำหนัก: เรื่องที่ไม่ได้เล่นนานจะมีโอกาสออกมากขึ้น
  const last = {};
  S.history.forEach((h) => (last[h.topic] = h.date));
  const pool = TOPICS.filter((t) => t.id !== exclude).map((t) => ({
    t, w: last[t.id] ? Math.min(30, daysBetween(last[t.id], ymd()) + 1) : 30,
  }));
  let r = Math.random() * pool.reduce((a, b) => a + b.w, 0);
  for (const p of pool) if ((r -= p.w) <= 0) return p.t.id;
  return pool[0].t.id;
}
function ensureToday() {
  if (!S.today || S.today.date !== ymd()) { S.today = { date: ymd(), topic: pickTopic(), rerolls: 0 }; save(); }
}
const dueReviews = () => S.reviews.filter((r) => r.due <= ymd());
const doneToday = () => S.lastDate === ymd();
// เป้าหมาย: ดีขึ้น 1% ทุกวันนับจากวันแรก
const targetIndex = () => (S.startDate ? 100 * Math.pow(1.01, daysBetween(S.startDate, ymd()) + (doneToday() ? 1 : 0)) : 100);

// ---------- หน้าหลัก ----------
function renderHome() {
  ensureToday();
  const t = topicById(S.today.topic);
  $("t-emo").textContent = t.emo;
  $("t-name").textContent = t.name;
  $("t-desc").textContent = t.desc;
  $("t-lvl").textContent = `ระดับ ${levelOf(t.id)} / 10`;
  $("s-index").textContent = S.index.toFixed(1);
  const tgt = targetIndex();
  $("s-target").innerHTML = `เป้า ${tgt.toFixed(1)} <span class="${S.index >= tgt ? "up" : "down"}">${S.index >= tgt ? "▲" : "▼"}</span>`;
  $("s-streak").textContent = S.streak && (S.lastDate === ymd() || S.lastDate === addDays(ymd(), -1)) ? S.streak : 0;
  $("s-due").textContent = dueReviews().length;
  $("btn-reroll").disabled = S.today.rerolls >= 2;
  $("btn-reroll").textContent = `🎲 สุ่มใหม่ (${2 - S.today.rerolls})`;
  $("done-note").classList.toggle("hidden", !doneToday());
  $("btn-start").textContent = doneToday() ? "ฝึกเพิ่ม →" : "เริ่มฝึกวันนี้ →";

  $("levels").innerHTML = TOPICS.map((x) => `<div class="lv-item">${x.emo} ${esc(x.name)}<br><b>Lv ${levelOf(x.id)}</b></div>`).join("");
  $("hist").innerHTML = S.history.length
    ? S.history.slice(-15).reverse().map((h) => `<div><span class="mono">${h.date}</span> · ${topicById(h.topic).emo} ${esc(h.concept)} · ${h.correct}/${h.total}${h.note ? ` — “${esc(h.note)}”` : ""}</div>`).join("")
    : "<div>ยังไม่มีบันทึก เริ่มวันแรกได้เลย</div>";
  renderChart();
}

function renderChart() {
  const pts = S.history.filter((h) => h.counted);
  if (!pts.length) { $("chart").innerHTML = `<p style="color:var(--muted);font-size:13px">กราฟจะเริ่มแสดงหลังฝึกวันแรก</p>`; return; }
  const W = 640, H = 160, P = 28;
  const days = Math.max(7, daysBetween(S.startDate, ymd()) + 1);
  const series = [{ d: -1, v: 100 }, ...pts.map((p) => ({ d: daysBetween(S.startDate, p.date), v: p.index }))];
  const maxV = Math.max(100 * Math.pow(1.01, days), ...series.map((s) => s.v)) * 1.01;
  const minV = Math.min(100, ...series.map((s) => s.v)) * 0.995;
  const x = (d) => P + ((d + 1) / days) * (W - P - 8);
  const y = (v) => H - 18 - ((v - minV) / (maxV - minV)) * (H - 30);
  const target = Array.from({ length: days + 1 }, (_, i) => `${x(i - 1)},${y(100 * Math.pow(1.01, i))}`).join(" ");
  const mine = series.map((s) => `${x(s.d)},${y(s.v)}`).join(" ");
  $("chart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%">
    <polyline points="${target}" fill="none" stroke="#727c8b" stroke-dasharray="4 4" stroke-width="1.5"/>
    <polyline points="${mine}" fill="none" stroke="#e2683f" stroke-width="2.5"/>
    ${series.map((s) => `<circle cx="${x(s.d)}" cy="${y(s.v)}" r="3" fill="#e2683f"/>`).join("")}
    <text x="${P}" y="${H - 4}">วันที่ 1</text><text x="${W - 60}" y="${H - 4}">วันที่ ${days}</text>
    <text x="2" y="${y(maxV / 1.01) + 4}">${(maxV / 1.01).toFixed(0)}</text><text x="2" y="${y(100) + 4}">100</text>
  </svg><div style="font-size:12px;color:var(--muted)"><span style="color:var(--accent)">━</span> คุณ &nbsp; <span>┅</span> เป้าหมาย 1.01ⁿ</div>`;
}

// ---------- เซสชันฝึก ----------
let run = null; // { items:[{kind, q, choices, answer, why, ref?}], i, correct, lesson, wrong:[] }

async function fetchLesson(topicId) {
  const t = topicById(topicId);
  const r = await fetch("/api/one/lesson", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ topic: `${t.name} (${t.desc})`, level: levelOf(topicId), recent: S.concepts[topicId] || [] }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

async function start() {
  $("home-err").textContent = "";
  const topicId = S.today.topic;
  const reviews = dueReviews().slice(0, 3);
  run = { topicId, items: reviews.map((r) => ({ kind: "review", ...r, ref: r.id })), i: 0, correct: 0, lessonP: fetchLesson(topicId) };
  run.lessonP.catch(() => {}); // จับ error ไว้ก่อน แสดงตอนถึงคิว
  $("home").classList.add("hidden");
  $("session").classList.remove("hidden");
  if (run.items.length) showQuestion(); else await showLesson();
}

async function showLesson() {
  setStep("บทเรียนวันนี้", 0);
  $("stage").innerHTML = `<p><span class="spin">◐</span> กำลังเตรียมบทเรียนให้ตรงระดับของคุณ…</p>`;
  try {
    const L = await run.lessonP;
    run.lesson = L;
    run.lessonStart = run.items.length;
    L.questions.forEach((q) => run.items.push({ kind: "lesson", ...q }));
    $("stage").innerHTML = `<div class="tag">${topicById(run.topicId).emo} แนวคิดใหม่ · ระดับ ${L.level}</div>
      <h2 style="margin:6px 0 10px">${esc(L.concept.title)}</h2>
      <p style="white-space:pre-line">${esc(L.concept.explain)}</p>
      <div class="why"><b>ตัวอย่าง:</b> ${esc(L.concept.example)}</div>
      <div class="row"><button class="primary" id="go-q">เข้าใจแล้ว ไปทำแบบทดสอบ →</button></div>`;
    $("go-q").onclick = showQuestion;
  } catch (e) {
    $("stage").innerHTML = `<p class="err">โหลดบทเรียนไม่สำเร็จ: ${esc(e.message)}</p>
      <div class="row"><button id="retry">ลองใหม่</button><button id="home-btn">กลับหน้าหลัก</button></div>`;
    $("retry").onclick = () => { run.lessonP = fetchLesson(run.topicId); showLesson(); };
    $("home-btn").onclick = backHome;
  }
}

function setStep(label, frac) {
  $("q-step").textContent = label;
  $("q-bar").style.width = `${Math.round(frac * 100)}%`;
}

function showQuestion() {
  const it = run.items[run.i];
  const total = run.lesson ? run.items.length : run.items.length + 5;
  setStep(`${it.kind === "review" ? "🔁 ทบทวน" : "✏️ แบบทดสอบ"} · ข้อ ${run.i + 1}/${total}`, run.i / total);
  $("stage").innerHTML = `<div class="tag">${it.kind === "review" ? "เรื่องที่เคยตอบผิด — ลองอีกครั้ง" : esc(run.lesson.concept.title)}</div>
    <h3 style="margin:6px 0 0;white-space:pre-line">${esc(it.q)}</h3>
    <div class="choices">${it.choices.map((c, k) => `<button class="choice" data-k="${k}">${"ABCD"[k] || k + 1}. ${esc(c)}</button>`).join("")}</div>
    <div id="fb"></div>`;
  document.querySelectorAll(".choice").forEach((b) => (b.onclick = () => answer(+b.dataset.k)));
}

function answer(k) {
  const it = run.items[run.i];
  const ok = k === it.answer;
  document.querySelectorAll(".choice").forEach((b) => {
    b.disabled = true;
    const kk = +b.dataset.k;
    if (kk === it.answer) b.classList.add("right");
    else if (kk === k) b.classList.add("wrong");
  });
  it.ok = ok;
  if (ok) run.correct++;
  updateReview(it, ok);
  const last = run.i === run.items.length - 1 && run.lesson;
  $("fb").innerHTML = `<div class="why"><b class="${ok ? "up" : "down"}">${ok ? "✓ ถูกต้อง" : "✗ ยังไม่ใช่"}</b> — ${esc(it.why)}</div>
    <div class="row"><button class="primary" id="next">${last ? "ดูสรุปผล →" : "ข้อต่อไป →"}</button></div>`;
  $("next").onclick = next;
}

function updateReview(it, ok) {
  const today = ymd();
  if (it.kind === "review") {
    const r = S.reviews.find((x) => x.id === it.ref);
    if (!r) return;
    if (ok) {
      r.box++;
      if (r.box >= BOXES.length) S.reviews = S.reviews.filter((x) => x !== r); // จำได้แล้ว
      else r.due = addDays(today, BOXES[r.box]);
    } else { r.box = 0; r.due = addDays(today, 1); }
  } else if (!ok) {
    S.reviews.push({ id: Date.now() + "-" + Math.random().toString(36).slice(2, 7), topic: run.topicId,
      q: it.q, choices: it.choices, answer: it.answer, why: it.why, box: 0, due: addDays(today, 1) });
  }
  save();
}

function next() {
  run.i++;
  if (!run.lesson && run.i >= run.items.length) return showLesson();
  if (run.i >= run.items.length) return finish();
  showQuestion();
}

function finish() {
  const total = run.items.length;
  const acc = run.correct / total;
  const lessonItems = run.items.slice(run.lessonStart);
  const lessonAcc = lessonItems.length ? lessonItems.filter((it) => it.ok).length / lessonItems.length : acc;
  const today = ymd();
  const counted = !doneToday();
  const before = S.index;
  const oldLv = levelOf(run.topicId);
  // ความยากปรับอัตโนมัติ: เป้าคือถูก ~80%
  let lv = oldLv;
  if (lessonAcc >= 0.8) lv = Math.min(10, lv + 1);
  else if (lessonAcc < 0.5) lv = Math.max(1, lv - 1);
  S.levels[run.topicId] = lv;
  (S.concepts[run.topicId] ||= []).push(run.lesson.concept.title);
  S.concepts[run.topicId] = S.concepts[run.topicId].slice(-30);
  if (counted) {
    if (!S.startDate) S.startDate = today;
    S.streak = S.lastDate === addDays(today, -1) ? S.streak + 1 : 1;
    S.lastDate = today;
    S.index = S.index * (1 + 0.01 * acc); // ถูกหมด = +1% เต็ม
  }
  const entry = { date: today, topic: run.topicId, concept: run.lesson.concept.title, correct: run.correct, total, index: S.index, counted, note: "" };
  S.history.push(entry);
  save();

  setStep("สรุปผลวันนี้", 1);
  const gain = ((S.index / before - 1) * 100).toFixed(2);
  $("stage").innerHTML = `<div class="tag">เสร็จแล้ว 🎉</div>
    <h2 style="margin:6px 0">ถูก ${run.correct}/${total} ข้อ (${Math.round(acc * 100)}%)</h2>
    <p>${counted ? `ดัชนีความเก่ง <b class="mono">${before.toFixed(1)} → ${S.index.toFixed(1)}</b> <span class="up">(+${gain}%)</span>` : "วันนี้นับคะแนนไปแล้ว รอบนี้เป็นการฝึกเพิ่ม"}</p>
    <p>${topicById(run.topicId).emo} ระดับ: <b>${oldLv} → ${lv}</b> ${lv > oldLv ? "⬆️ เก่งขึ้น! พรุ่งนี้จะยากขึ้นนิดนึง" : lv < oldLv ? "⬇️ ปรับให้ง่ายลงหน่อย ค่อยๆ ไป" : "➡️ ระดับนี้กำลังพอดี"}</p>
    <p style="color:var(--soft);font-size:14px">ข้อที่ตอบผิดจะกลับมาให้ทบทวนพรุ่งนี้ · รอทบทวนทั้งหมด ${S.reviews.length} ข้อ</p>
    <div class="tag" style="margin-top:14px">วันนี้ได้เรียนรู้อะไร? (1 ประโยค)</div>
    <textarea id="note" placeholder="เช่น RSI ต่ำกว่า 30 ไม่ได้แปลว่าต้องเด้งเสมอ…"></textarea>
    <div class="row"><button class="primary" id="fin">บันทึก & กลับหน้าหลัก</button></div>`;
  $("fin").onclick = () => { entry.note = $("note").value.trim().slice(0, 200); save(); backHome(); };
}

function backHome() {
  run = null;
  $("session").classList.add("hidden");
  $("home").classList.remove("hidden");
  renderHome();
  window.scrollTo(0, 0);
}

// ---------- ปุ่ม ----------
$("btn-start").onclick = start;
$("btn-reroll").onclick = () => {
  if (S.today.rerolls >= 2) return;
  S.today.topic = pickTopic(S.today.topic);
  S.today.rerolls++;
  save();
  renderHome();
};
$("btn-reset").onclick = () => {
  if (!confirm("ล้างความคืบหน้าทั้งหมด? (ย้อนกลับไม่ได้)")) return;
  localStorage.removeItem(KEY);
  S = load();
  renderHome();
};

renderHome();
