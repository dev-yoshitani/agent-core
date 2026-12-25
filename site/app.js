// The desk: two sheets, and one thread for each fact. Every verdict and message is agent_core's own;
// report.py asks for it, once when the page is built and again in worker.js when a visitor edits.
const root = document.documentElement;
const $ = (selector, from = document) => from.querySelector(selector), $$ = (selector, from = document) => [...from.querySelectorAll(selector)];
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const desk = $("#desk"), board = $("#threads"), kind = $("#profile");
const SIDES = ["before", "after"], MOST = 90;
const sheets = Object.fromEntries(SIDES.map((side) => {
  const box = $(`[data-side="${side}"]`);
  return [side, { side, box, paper: $(".paper", box), mirror: $(".mirror", box), area: $("textarea", box), file: $(".file", box), card: $(".card", box), name: "", given: null }];
}));
let samples = {}, threads = [], result = null, turn = 0, timer = 0, moving = 0, last = 0, engine = null, awake = false;

const make = (name, className, parent) => { const node = document.createElementNS("http://www.w3.org/2000/svg", name); if (className) node.setAttribute("class", className); parent.append(node); return node; };
const point = ([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`;
const mix = (from, to, share) => from.map((p, i) => [p[0] + (to[i][0] - p[0]) * share, p[1] + (to[i][1] - p[1]) * share]);

/* ---------- the two sheets ---------- */

/* The mirror holds the same words behind the text box, because a text box cannot say where its words are. */
function copy(sheet) { sheet.mirror.textContent = `${sheet.area.value}\u200b`; }

function write(sheet, text, name, given = null) {
  sheet.name = name; sheet.given = given; sheet.file.textContent = name;
  sheet.area.value = text ?? ""; sheet.area.hidden = text === null; sheet.paper.scrollTop = 0; copy(sheet);
  sheet.card.hidden = text !== null;
  if (text === null) { sheet.card.innerHTML = "<b></b>この中身は読めませんでした"; sheet.card.firstChild.textContent = name; }
}

/* ---------- threads ---------- */

function measure(sheet) {
  const base = desk.getBoundingClientRect(), paper = sheet.paper.getBoundingClientRect(), words = sheet.mirror.firstChild, range = document.createRange();
  Object.assign(sheet, { left: paper.left - base.left, right: paper.right - base.left, top: paper.top - base.top, bottom: paper.bottom - base.top });
  const clip = $(`#clip-${sheet.side} rect`, board);
  for (const [key, value] of Object.entries({ x: sheet.left, y: sheet.top, width: paper.width, height: paper.height })) clip.setAttribute(key, value);
  return (mark) => {
    if (!mark || mark.to > words.length) return [];
    range.setStart(words, mark.from); range.setEnd(words, mark.to);
    return [...range.getClientRects()].filter((r) => r.width > 0).map((r) => ({ left: r.left - base.left, right: r.right - base.left, top: r.top - base.top, bottom: r.bottom - base.top }));
  };
}

/* Threads that leave the same line run side by side, a little lower each time. */
function stagger(ends, inner) {
  const rows = new Map();
  for (const end of ends) { const row = Math.round(end.bottom / 6); if (!rows.has(row)) rows.set(row, []); rows.get(row).push(end); }
  for (const row of rows.values()) row.sort((a, b) => inner(a) - inner(b)).forEach((end, n) => { end.y = end.bottom + 2 + Math.min(n, 4) * 3.4; });
}

function place() {
  if (!result) return;
  const { before, after } = sheets, inBefore = measure(before), inAfter = measure(after);
  for (const t of threads) {
    const a = inBefore(result.before.marks[t.from]), b = t.to === null ? [] : inAfter(result.after.marks[t.to]);
    t.a = a.length ? { ...a.at(-1), rects: a } : null; t.b = b.length ? { ...b[0], rects: b } : null;
  }
  stagger(threads.flatMap((t) => t.a ?? []), (end) => -end.right);
  stagger(threads.flatMap((t) => t.b ?? []), (end) => end.left);
  const seen = (sheet, end) => end && end.y > sheet.top && end.y < sheet.bottom;
  for (const t of threads) {
    for (const [sheet, end, glow, under, lead] of [[before, t.a, t.glowA, t.underA, t.leadA], [after, t.b, t.glowB, t.underB, t.leadB]]) {
      const from = end && (sheet === before ? end.right : end.left), to = sheet === before ? sheet.right : sheet.left;
      glow.setAttribute("d", end && t.state === "broken" ? end.rects.map((r) => `M${point([r.left - 2, r.top - 2])}H${r.right + 2}V${r.bottom + 1}H${r.left - 2}Z`).join("") : "");
      const own = sheet === before ? end?.rects.length - 1 : 0;   // A fact that wraps is underlined on both lines; its thread leaves from one.
      under.setAttribute("d", end ? end.rects.map((r, n) => `M${point([r.left, n === own ? end.y : r.bottom + 2])}H${r.right}`).join("") : "");
      lead.setAttribute("d", end ? `M${point([from, end.y])}H${to}` : "");
    }
    t.start = seen(before, t.a) ? [before.right, t.a.y] : null;
    t.end = seen(after, t.b) ? [after.left, t.b.y] : null;
    hang(t);
  }
  const wave = result.after.style.flatMap(inAfter).map((r) => { let d = `M${point([r.left, r.bottom + 3])}`; for (let x = r.left; x < r.right - 3; x += 6) d += "q1.5-3.4 3 0t3 0"; return d; });
  $(".wave", board).setAttribute("d", wave.join(""));
}

/* A tied thread runs from sheet to sheet. A broken one is two ropes, each hanging from its own sheet. */
function hang(t) {
  const { start, end } = t, gap = sheets.after.left - sheets.before.right, floor = desk.clientHeight;
  if (t.state === "kept") {
    t.ropeA.setAttribute("d", start && end ? `M${point(start)}C${point([start[0] + gap / 2, start[1] + t.s * 60])} ${point([end[0] - gap / 2, end[1] + t.s * 60])} ${point(end)}` : "");
    return;
  }
  const half = (here, there, way, drop) => {
    const pull = [here[0] + way * gap / 2, here[1]], other = [there[0] - way * gap / 2, there[1]], mid = (p, q) => [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2];
    const near = mid(here, pull), far = mid(pull, other), tied = [here, near, mid(near, far), mid(mid(near, far), mid(far, mid(other, there)))];
    const fall = Math.max(26, Math.min(drop, floor - here[1] - 10)), reach = gap * (.27 + t.lean * .13);
    const loose = [here, [here[0] + way * reach, here[1]], [here[0] + way * (reach + gap * .14), here[1] + fall * .3], [here[0] + way * (reach + gap * .05), here[1] + fall]];
    const now = mix(tied, loose, t.s), tip = now[3], slope = Math.atan2(tip[1] - now[2][1], tip[0] - now[2][0]);
    // The torn end: a few loose fibres, none of them the same length.
    const fibre = ([turn, bend, length]) => { const l = length * Math.min(1, Math.abs(t.s)), at = (angle, far) => [tip[0] + Math.cos(slope + angle) * far, tip[1] + Math.sin(slope + angle) * far]; return `M${point(tip)}Q${point(at(turn, l * .6))} ${point(at(turn + bend, l))}`; };
    return [`M${point(now[0])}C${now.slice(1).map(point).join(" ")}`, t.state === "broken" ? [[-.2, -.3, 15], [.05, .1, 10], [.25, .35, 13], [.1, -.12, 18]].map(fibre).join("") : ""];
  };
  const a = start ? half(start, end ?? [sheets.after.left, start[1]], 1, t.drop) : ["", ""], b = end ? half(end, start ?? [sheets.before.right, end[1]], -1, t.drop * .82) : ["", ""];
  t.ropeA.setAttribute("d", a[0]); t.ropeB.setAttribute("d", b[0]); t.fray.setAttribute("d", a[1] + b[1]);
}

function swing(now) {
  const step = Math.min(32, now - last) / 4000; last = now; let still = true;
  for (const t of threads) {
    const goal = t.cut ? 1 : 0;
    for (let i = 0; i < 4; i++) { t.v += (170 * (goal - t.s) - 9 * t.v) * step; t.s += t.v * step; }
    if (Math.abs(goal - t.s) + Math.abs(t.v) / 20 > .003) still = false; else { t.s = goal; t.v = 0; }
    hang(t);
  }
  moving = still ? 0 : requestAnimationFrame(swing);
}

/* Let go of the threads that agent_core reports, and let the others tremble a little. */
function cut() {
  for (const t of threads) { if (t.state !== "kept") t.cut = true; else if (threads.some((other) => other.state === "broken" && other.s < 1)) t.v = (t.lean - .5) * 5; }
  if (calm.matches) { for (const t of threads) { t.s = t.cut ? 1 : 0; t.v = 0; hang(t); } return; }
  last = performance.now(); if (!moving) moving = requestAnimationFrame(swing);
}

function tie(next) {
  const old = new Map(threads.map((t) => [t.name, t])); result = next;
  board.classList.remove("picked");
  board.innerHTML = '<defs><clipPath id="clip-before"><rect/></clipPath><clipPath id="clip-after"><rect/></clipPath></defs><g clip-path="url(#clip-after)"><path class="wave"/></g>';
  const loose = next.threads.filter((t) => t.state !== "kept"), kept = next.threads.filter((t) => t.state === "kept");
  threads = [...kept.slice(0, Math.max(0, MOST - loose.length)), ...loose.slice(0, MOST)].map((t, n) => {
    const mark = next.before.marks[t.from], group = make("g", `thread ${t.state}`, board), inA = make("g", "", group), inB = make("g", "", group), gap = make("g", "gap", group);
    inA.setAttribute("clip-path", "url(#clip-before)"); inB.setAttribute("clip-path", "url(#clip-after)");
    const name = `${mark.kind} ${mark.key}`, was = old.get(name);
    return { ...t, name, group, lean: (n * .618) % 1, drop: 74 + (n * 47) % 62, cut: false, s: t.state !== "kept" && was?.state === t.state ? 1 : 0, v: 0,
      glowA: make("path", "glow", inA), glowB: make("path", "glow", inB), underA: make("path", "under", inA), underB: make("path", "under", inB),
      leadA: make("path", "lead-line", inA), leadB: make("path", "lead-line", inB), ropeA: make("path", "rope", gap), ropeB: make("path", "rope", gap), fray: make("path", "fray", gap) };
  });
  place();
}

/* ---------- the verdict ---------- */

function item(label, words, className = "") {
  const li = document.createElement("li"); li.className = className;
  if (label) { const b = document.createElement("b"); b.textContent = label; li.append(b); }
  const span = document.createElement("span"); span.textContent = words; li.append(span); return li;
}

function judge(next) {
  const facts = next.threads.length, lost = next.threads.filter((t) => t.state === "broken").length, open = next.threads.some((t) => t.state === "open");
  root.classList.remove("asking"); root.dataset.verdict = next.verdict; $("#word").textContent = next.verdict;
  $("#count").textContent = (open ? `推敲前から事実を${facts}つ読み取りましたが、推敲後と見比べられませんでした。` : lost ? `見比べた事実は${facts}つ、変わったか消えた疑いは${lost}つ。` : `見比べた事実は${facts}つ。`) + `終了コードは${next.exit}です。`;
  const phrase = (n) => { const mark = next.after.style.find((m) => m.finding === n); return mark ? `（${next.after.text.slice(mark.from, mark.to)}）` : ""; };
  const where = (f) => (f.place ? `（${f.place}）` : f.line && (f.side === "before" ? next.before : next.after).text?.includes("\n") ? `（${f.side === "before" ? "推敲前" : "推敲後"}の${f.line}行目）` : "");
  const lines = [
    ...next.findings.map((f, n) => { const li = item(next.verdict === "ERROR" ? "エラー" : f.severity === "error" ? "不合格" : "注意", f.text + phrase(n) + where(f), f.severity === "error" ? "" : "mild"); li.dataset.finding = n; return li; }),
    ...next.skipped.map((s) => item("未検査", s.reason)),
  ];
  if (!lines.length) lines.push(item("", next.summary, "plain"));
  const rest = lines.length - 12;
  $("#findings").replaceChildren(...lines.slice(0, 12), ...(rest > 0 ? [item("", `ほかに${rest}件あります。`, "plain")] : []));
  $('meta[name="theme-color"]').content = { PASS: "#0f5b46", FAIL: "#b1251b", PARTIAL: "#8a5b00", ERROR: "#43356b" }[next.verdict];
}

function wait(words = "") {
  root.dataset.verdict = "wait"; root.classList.toggle("asking", !!words);
  if (words) { $("#count").textContent = words; $("#findings").replaceChildren(); }
}

/* ---------- samples ---------- */

function pick(id, slow = !calm.matches) {
  const { sample, result: answer } = samples[id], mine = ++turn; clearTimeout(timer);
  for (const button of $$(".samples button")) button.setAttribute("aria-pressed", button.dataset.sample === id);
  kind.value = sample.profile; threads = [];
  write(sheets.before, sample.before, "draft_before.md");
  write(sheets.after, sample.after ?? null, sample.after_file?.name ?? "draft_after.md", sample.after_file ? { name: sample.after_file.name, bytes: new TextEncoder().encode(sample.after_file.content) } : null);
  if (slow) wait();
  tie(answer);
  timer = setTimeout(() => { if (mine === turn) { cut(); judge(answer); } }, slow ? 620 : 0);
}

/* ---------- the visitor's own text ---------- */

function wake() {
  if (engine) return engine;
  engine = new Worker("worker.js", { type: "module" });
  engine.addEventListener("message", ({ data }) => {
    awake = true;
    if (data.turn !== turn) return;
    if (data.problem) { console.error(data.problem); wait("検査の途中で問題が起きました。文章を少し変えて、もう一度試してください。"); return; }
    for (const side of SIDES) if (sheets[side].given) write(sheets[side], data.result[side].text, sheets[side].name, sheets[side].given);
    tie(data.result); cut(); judge(data.result);
  });
  engine.addEventListener("error", (event) => { console.error(event.message); engine = null; wait("このブラウザでは検査を動かせませんでした。見本はそのまま見られます。"); });
  return engine;
}

function ask(delay = 220) {
  const mine = ++turn; clearTimeout(timer);
  for (const button of $$(".samples button")) button.setAttribute("aria-pressed", false);
  if (!SIDES.every((side) => sheets[side].given || sheets[side].area.value.trim())) { clearDesk(); wait("推敲前と推敲後の両方に文章を入れると、ここに結果が出ます。"); return; }
  if (!awake) { clearDesk(); wait("検査プログラムを読み込んでいます。"); }
  const pack = ({ name, given, area }) => ({ name: given?.name ?? name, data: given?.bytes ?? area.value });
  timer = setTimeout(() => wake().postMessage({ turn: mine, profile: kind.value, before: pack(sheets.before), after: pack(sheets.after) }), delay);
}

function clearDesk() { result = null; threads = []; board.innerHTML = ""; }

async function take(sheet, file) {
  if (!file) return;
  if (file.size > 8e6) { clearDesk(); wait("8MBまでのファイルを置いてください。"); return; }
  write(sheet, "", file.name, { name: file.name, bytes: new Uint8Array(await file.arrayBuffer()) }); ask(0);
}

for (const sheet of Object.values(sheets)) {
  sheet.area.addEventListener("focus", wake, { once: true });
  sheet.area.addEventListener("input", () => { if (sheet.given) { sheet.given = null; sheet.name = `draft_${sheet.side}.md`; sheet.file.textContent = sheet.name; } copy(sheet); ask(); });
  sheet.paper.addEventListener("scroll", place, { passive: true });
  $(".open", sheet.box).addEventListener("click", () => {
    const input = Object.assign(document.createElement("input"), { type: "file", accept: ".docx,.md,.markdown,.txt,.text" });
    input.addEventListener("change", () => take(sheet, input.files[0])); input.click();
  });
  sheet.box.addEventListener("dragover", (event) => { event.preventDefault(); sheet.box.classList.add("over"); });
  sheet.box.addEventListener("dragleave", () => sheet.box.classList.remove("over"));
  sheet.box.addEventListener("drop", (event) => { event.preventDefault(); sheet.box.classList.remove("over"); if (event.dataTransfer.files.length) take(sheet, event.dataTransfer.files[0]); else { write(sheet, event.dataTransfer.getData("text/plain"), `draft_${sheet.side}.md`); ask(0); } });
}
kind.addEventListener("change", () => ask(0));
$("#clear").addEventListener("click", () => { for (const side of SIDES) write(sheets[side], "", `draft_${side}.md`); ask(0); sheets.before.area.focus(); });

/* Point at a fact, or at a message, to follow its thread. */
function follow(match) {
  const hot = match ? threads.filter(match) : [];
  board.classList.toggle("picked", hot.length > 0);
  for (const t of threads) t.group.classList.toggle("hot", hot.includes(t));
}
desk.addEventListener("pointermove", (event) => {
  const base = desk.getBoundingClientRect(), x = event.clientX - base.left, y = event.clientY - base.top;
  const on = (end) => end?.rects.some((r) => x >= r.left && x <= r.right && y >= r.top - 4 && y <= r.bottom + 8);
  follow((t) => on(t.a) || on(t.b));
});
desk.addEventListener("pointerleave", () => follow(null));
$("#findings").addEventListener("pointerover", (event) => { const li = event.target.closest("[data-finding]"); follow(li && ((t) => t.finding === Number(li.dataset.finding))); });
$("#findings").addEventListener("pointerleave", () => follow(null));

for (const button of $$("[data-sample]")) button.addEventListener("click", () => {
  if (!samples[button.dataset.sample]) return;
  if (button.closest(".bands")) $("#title").scrollIntoView({ block: "start" });
  pick(button.dataset.sample);
});
for (const button of $$("[data-copy]")) button.addEventListener("click", async () => {
  const code = $("code", button.parentElement);
  try { await navigator.clipboard.writeText(code.textContent); button.textContent = "コピーしました"; } catch { getSelection().selectAllChildren(code); button.textContent = "選択しました"; }
  setTimeout(() => { button.textContent = "コピー"; }, 1800);
});

new ResizeObserver(place).observe(desk);
document.fonts.ready.then(place); document.fonts.addEventListener?.("loadingdone", place);

try {
  const [given, built] = await Promise.all(["samples.json", "built/results.json"].map(async (path) => { const answer = await fetch(path); if (!answer.ok) throw new Error(`${path}: ${answer.status}`); return answer.json(); }));
  samples = Object.fromEntries(given.samples.map((sample) => [sample.id, { sample, result: built.samples[sample.id] }]));
  await document.fonts.ready;
  pick("changed");
} catch (problem) {   // The finished result is already written in the page.
  console.error(problem); root.dataset.verdict = "FAIL"; for (const sheet of Object.values(sheets)) copy(sheet);
}
