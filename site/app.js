"use strict";
const $ = id => document.getElementById(id);
const store = {   // บางโหมดของเบราว์เซอร์ห้ามใช้ localStorage เว็บต้องยังใช้ได้
  get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set(k, v) { try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, JSON.stringify(v)); } catch { /* ไม่จำก็ได้ */ } }
};
let lang = store.get("lang") === "en" ? "en" : "th";   // เริ่มเป็นภาษาไทยเสมอ จนกว่าผู้ใช้จะกดเปลี่ยนเอง
let T = TEXT[lang], items = [], nextId = 1, ready = false, busy = "", last = null, memory = null;
let chosen = new Set(), anchor = 0, summary = false, sort = null, undoable = null;
let multi = false;   // โหมดติ๊กเลือกหลายไฟล์
const opened = new Set();   // ปลั๊กอินที่กางดูชื่อไฟล์อยู่ในสรุป
let queue = Promise.resolve();

// ---------- คุยกับตัวแปลง
const worker = new Worker("worker.js"), waiting = new Map();
let calls = 0;
const call = (fn, ...args) => new Promise((ok, no) => { waiting.set(++calls, {ok, no}); worker.postMessage({id: calls, fn, args}); });
worker.onmessage = ({data}) => {
  if ("ready" in data) return data.ready ? started() : fatal(data.error);
  const w = waiting.get(data.id); waiting.delete(data.id);
  data.error ? w.no(new Error(data.error)) : w.ok(data.out);
};
worker.onerror = e => fatal(e.message);
let broken = false;
function fatal(why) { console.error(why); broken = true; render(); toast(T.fatal, {bad: true, keep: true}); }

async function started() {
  await share();
  const list = await call("versions"), want = store.get("target");
  $("target").add(new Option(T.custom, "custom")); for (const v of list) $("target").add(new Option(v.label, v.id));
  if (want === "custom" || list.some(v => v.id === want)) $("target").value = want;
  await ownInfo(); ready = true; render(); rescan(false);   // โฟลเดอร์ที่เคยอนุญาตไว้ อ่านใหม่ให้เองเหมือนโปรแกรม
}

// ---------- ข้อความบนจอ
function say(id, text) { const e = $(id); e.textContent = text || ""; e.hidden = !text; }
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function icon(name) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"), u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  s.setAttribute("class", "ic"); s.setAttribute("aria-hidden", "true"); u.setAttribute("href", "#i-" + name); s.append(u); return s;
}
function dot(state) {
  const d = el("span", "dot " + state); d.title = T.state[state]; d.role = "img"; d.ariaLabel = T.state[state];
  d.append({Found: () => icon("check"), Stock: () => icon("check"), Missing: () => icon("x"), Unknown: () => "?", Other: () => "!"}[state]()); return d;
}
const label = (id, text) => { $(id).lastElementChild.textContent = text; };
let toastTimer;
function toast(text, {undo = false, bad = false, keep = false} = {}) {
  clearTimeout(toastTimer); const t = $("toast"); t.hidden = !text; if (!text) return;
  t.firstElementChild.textContent = text; t.className = bad ? "err" : ""; $("undo").hidden = !undo;
  if (!keep) toastTimer = setTimeout(() => { t.hidden = true; }, 12000);
}

const COLS = ["file", "type", "version", "fl", "count", "result"];
const cell = (i, c) => ({
  file: i.name, type: i.ok ? i.project ? T.project : T.preset : "-", version: i.ok ? i.version || T.nover : "-", fl: i.ok ? i.fl : "-", count: i.ok ? i.plugins.length : "-",
  result: i.ok === false ? T.unreadable + i.error : i.result ? i.result.ok ? T.ok + (i.result.same ? T.same : "") + (i.result.lost ? T.lost : "") : i.result.error : i.mismatch ? "⚠ " + T.mismatch : ""
})[c];
function shown() {
  const q = $("find").value.trim().toLowerCase();
  const out = q ? items.filter(i => [i.name, ...(i.plugins || []).flatMap(p => [p.name, p.vendor])].join(" ").toLowerCase().includes(q)) : [...items];
  if (sort) out.sort((a, b) => String(cell(a, sort.col)).localeCompare(String(cell(b, sort.col)), undefined, {numeric: true}) * sort.dir);
  return out;
}

function render() {
  T = TEXT[lang]; document.documentElement.lang = lang;
  for (const e of document.querySelectorAll("[data-t]")) e.textContent = T[e.dataset.t];
  label("lang", T.other); $("find").placeholder = T.find; $("find").ariaLabel = T.find;
  for (const [id, text] of [["remove", T.remove], ["again", T.again]]) { $(id).title = text; $(id).ariaLabel = text; }
  if (!$("target").options.length) $("target").add(new Option("", ""));
  $("target").options[0].textContent = T.choose; $("target").options[0].hidden = true; if ($("target").options[1]) $("target").options[1].textContent = T.custom;
  $("own").hidden = $("target").value !== "custom"; $("cbuild").placeholder = T.autobuild; $("cinfo").textContent = own ? own.text : T.badver; $("cinfo").className = own ? "" : "warn";
  $("vsteps").replaceChildren(...T.vsteps.map(([head, body]) => { const li = el("li"); li.append(el("b", "", head), el("span", "", body)); return li; }));
  const view = shown();
  if (items.length < 2) multi = false;
  $("multi").hidden = items.length < 2; label("multi", multi ? T.multidone : T.multi); $("multi").ariaPressed = String(multi);
  $("empty").hidden = !!view.length; $("emptytext").textContent = items.length ? T.nomatch : T.drop; $("emptynote").hidden = !!items.length;
  for (const id of ["remove", "clear", "undo", "pick", "pickdir"]) $(id).disabled = !!busy;
  $("again").disabled = !last;
  const some = !!memory;
  // วินโดวส์: คัดลอกที่อยู่ให้แล้ววางในหน้าต่างเลือกโฟลเดอร์ ไม่ต้องหาเอง เครื่องอื่นเลือกจากรูปโฟลเดอร์
  $("steps").hidden = !WIN; $("checkdo").hidden = $("spots").hidden = WIN; $("nofolderhelp").textContent = (WIN ? T.winhelp : "") + T.nofolderhelp;
  $("places").hidden = !WIN;
  $("places").replaceChildren(...SPOTS.map((_, n) => {
    const b = el("button", n === spot ? "hit" : ""), words = el("span"); b.type = "button"; b.disabled = !!busy; b.ariaPressed = String(n === spot); b.onclick = () => { spot = n; say("checksay"); render(); };
    words.append(el("b", "", "Image-Line"), el("small", "", T.places[n] + (gone.has(n) ? " • " + T.notthere : ""))); b.append(icon("folder"), words); return b;
  }));
  $("steps").replaceChildren(...T.steps.map(parts => { const li = el("li"), p = el("span"); p.append(...parts.map((x, n) => n % 2 ? el("kbd", "", x) : x)); li.append(p); return li; }));
  $("checkhelp").hidden = some; $("check").disabled = !ready || !!busy;
  label("check", busy === T.checking ? busy : some && window.showDirectoryPicker ? T.recheck : WIN ? T.checkstart : T.checkbtn);
  $("check").hidden = some && !window.showDirectoryPicker; $("otherdir").hidden = !some && !WIN; $("otherdir").textContent = some ? T.otherdir : T.pickown; $("addnote").hidden = $("folders").hidden = !some; $("otherdir").disabled = $("check").disabled;
  $("folders").replaceChildren(...(memory ? memory.folders : []).map(f => {
    const li = el("li"), words = el("span"), b = el("button"); b.type = "button"; b.append(icon("x")); b.title = b.ariaLabel = T.takeout; b.disabled = !!busy; b.onclick = () => takeOut(f);
    words.append(el("b", "", f.name), el("small", "", f.fl ? T.fromfl(f.names.length) : T.fromdir(f.names.length))); li.append(icon("folder"), words, b); return li;
  }));
  const day = t => new Date(t).toLocaleDateString(lang === "th" ? "th-TH" : "en-GB", {day: "numeric", month: "short", year: "numeric"});
  say("checked", some && T.checked(names().length, day(memory.at)));
  say("oldlist", outdated() && T.oldlist(day(newest())));
  $("heads").replaceChildren(...COLS.map((c, n) => {
    const th = el("th", "c-" + c), b = el("button", "", T.heads[n] + (sort && sort.col === c ? sort.dir > 0 ? " ▲" : " ▼" : "")); b.type = "button";
    if (c === "file" && multi) { const w = el("label", "allwrap"), x = el("input"); x.type = "checkbox"; x.id = "all"; x.onchange = () => tickAll(x.checked); w.append(x, el("span", "", T.all)); th.append(w); }
    b.onclick = () => { sort = {col: c, dir: sort && sort.col === c ? -sort.dir : 1}; render(); }; th.append(b); return th;
  }));
  $("list").replaceChildren(...view.map((i, n) => {
    const tr = el("tr", i.ok === false || i.result && !i.result.ok ? "err" : i.result ? i.result.lost ? "warn" : "done" : i.mismatch ? "warn" : "");
    for (const c of COLS) {
      const td = el("td", "c-" + c);
      if (c === "file") { const f = el("span", "fname"); if (multi) { const x = el("input", "tick"); x.type = "checkbox"; x.tabIndex = -1; x.ariaLabel = i.name; f.append(x); } f.append(icon(i.project ? "project" : "preset"), el("span", "", i.name)); td.append(f); }
      else td.textContent = cell(i, c);
      const lack = c === "count" && i.ok ? i.plugins.filter(p => p.state === "Missing").length : 0;
      if (lack) td.append(el("span", "lack", T.lack(lack)));
      tr.append(td);
    }
    tr.tabIndex = 0; tr.dataset.id = i.id;
    tr.onclick = e => choose(view, n, e);
    tr.onkeydown = e => {
      const to = {ArrowDown: n + 1, ArrowUp: n - 1}[e.key];
      if (to !== undefined && view[to]) { e.preventDefault(); $("list").children[to].focus(); if (!multi) choose(view, to, e); }
      else if (e.key === " " || e.key === "Enter") { e.preventDefault(); choose(view, n, e); }
    };
    return tr;
  }));
  select();
}
function choose(view, n, e) {
  if (multi) {   // ติ๊ก / เอาติ๊กออก กด Shift ค้างเพื่อติ๊กเป็นช่วง
    const id = view[n].id;
    if (e.shiftKey) for (const i of view.slice(Math.min(anchor, n), Math.max(anchor, n) + 1)) chosen.add(i.id);
    else chosen.has(id) ? chosen.delete(id) : chosen.add(id);
    anchor = n; summary = chosen.size > 1; return select();
  }
  if (e.shiftKey) { const [a, b] = [Math.min(anchor, n), Math.max(anchor, n)]; chosen = new Set(view.slice(a, b + 1).map(i => i.id)); }
  else if (e.ctrlKey || e.metaKey) { chosen.has(view[n].id) ? chosen.delete(view[n].id) : chosen.add(view[n].id); anchor = n; }
  else { chosen = new Set([view[n].id]); anchor = n; }
  summary = chosen.size > 1;
  if (summary) { multi = true; render(); $("list").children[n].focus(); } else select();   // Ctrl / Shift + คลิก ก็เข้าโหมดติ๊กให้เลย
}
function tickAll(on) { for (const i of shown()) on ? chosen.add(i.id) : chosen.delete(i.id); summary = chosen.size > 1; select(); }
$("multi").onclick = () => {
  multi = !multi; const keep = items.find(i => chosen.has(i.id));
  chosen = new Set(!multi && keep ? [keep.id] : []); summary = false; render();
};
// โหมดติ๊ก นับไฟล์ที่ติ๊กไว้ทั้งหมด แม้ช่องค้นหาจะซ่อนอยู่
const picked = () => (multi ? items : shown()).filter(i => chosen.has(i.id));
const todo = () => (multi && picked().length ? picked() : shown()).filter(i => i.ok);   // ไม่ได้ติ๊กอะไร = แปลงทั้งหมด
function paintGo() {
  const n = todo().length, ticked = multi ? picked().length : 0, all = items.length;
  $("go").disabled = !ready || broken || !!busy || !n || !aim();
  label("go", broken ? T.stopped : !ready ? T.loading : busy || (!n ? ticked ? T.badpicked : T.needfile : !aim() ? $("target").value ? T.needown : T.needver : ticked ? T.gopicked(n) : shown().length < all ? T.gofound(n, all) : T.go(n)));
  $("count").textContent = multi ? T.ticked(ticked, all) : T.count(all, items.filter(i => i.ok === false).length);
}
function outName(i) { const v = aim().split("."), dot = i.name.lastIndexOf("."); return `${i.name.slice(0, dot)} [FL ${v[0]}.${v[1]}]${i.name.slice(dot)}`; }

// ---------- แผงปลั๊กอินด้านขวา
function select() {
  for (const tr of $("list").children) { const on = chosen.has(+tr.dataset.id), x = tr.querySelector(".tick"); tr.ariaSelected = String(on); if (x) x.checked = on; }
  if ($("all")) { const view = shown(), n = view.filter(i => chosen.has(i.id)).length; $("all").checked = !!n && n === view.length; $("all").indeterminate = n > 0 && n < view.length; }
  paintGo();
  const sel = picked(), one = sel.length === 1 ? sel[0] : null, first = one || sel[0] || shown().find(i => i.ok);
  $("dest").lastElementChild.textContent = first && first.ok && aim() ? T.dest(outName(first)) : T.destnone;
  const all = sel.filter(i => i.ok).flatMap(i => i.plugins), list = summary && $("hide").checked ? all.filter(p => p.state !== "Stock") : all;
  $("ptitle").textContent = one ? one.name.replace(/\.[^.]+$/, "") : sel.length ? T.sumof(sel.length) : multi ? T.tickone : T.selectone; $("ptitle").title = one ? one.name : "";
  const used = summary ? tally(sel, list) : [], lost = used.filter(x => x.state === "Missing").length, cant = sel.filter(i => i.ok === false).length;
  $("psub").textContent = one && one.ok === false ? one.error : !summary ? T.plugins(list.length) : [T.plugins(used.length), lost && T.lack(lost), cant && !one && T.cantread(cant)].filter(Boolean).join(" • ");
  $("tabslots").textContent = one && one.project ? T.tabplugins : T.slots; $("tabslots").disabled = sel.length > 1;
  $("tabslots").ariaPressed = String(!summary); $("tabsum").ariaPressed = String(summary); $("hidewrap").hidden = !summary;
  const li = (cls, num, name, state) => { const e = el("li", cls + (state === "Missing" ? " Missing" : "")); if (num) e.append(el("b", "", num)); const s = el("span", "", name); s.title = name; e.append(s); if (state) e.append(dot(state)); return e; };
  const rows = [];
  if (summary) for (const [head, group] of sections(used)) {
    rows.push(li("sum head", "", `${head}  (${group.length})`));
    for (const p of group) {
      if (one) { rows.push(li("sum", "", p.name + (p.n > 1 ? `  ×${p.n}` : ""), p.state)); continue; }
      const key = p.vendor + "|" + p.name, e = li("sum fold", "", "", p.state), b = el("button"), isOpen = opened.has(key); b.type = "button"; b.ariaExpanded = String(isOpen); b.title = p.name;
      b.append(el("span", "nm", p.name), el("small", "", T.infiles(p.files.size)), el("i", "chev")); e.querySelector("span:not(.dot)").replaceWith(b);
      const inside = [...p.files].map(([i, n]) => { const f = li("infile", "", i.name + (n > 1 ? `  ×${n}` : "")); f.hidden = !isOpen; return f; });
      b.onclick = () => { const now = !opened.has(key); now ? opened.add(key) : opened.delete(key); b.ariaExpanded = String(now); for (const f of inside) f.hidden = !now; };
      rows.push(e, ...inside);
    }
  }
  else {
    const by = new Map(one && one.ok ? one.plugins.map(p => [p.slot, p]) : []);
    for (let k = 1; k <= Math.max(10, ...by.keys()); k++) { const p = by.get(k); rows.push(p ? li("", k, p.name, p.state) : li("none", k, "—")); }
  }
  $("plugins").replaceChildren(...rows);
  const n = {}; for (const p of summary ? used : list) if (p.state) n[p.state] = (n[p.state] || 0) + 1;
  const marks = Object.keys(T.state).filter(k => n[k]).map(k => { const s = el("span"); s.append(dot(k), `${n[k]} ${T.state[k]}`); return s; });
  if (!memory && all.length) { const b = el("button", "", T.legendnone); b.type = "button"; b.onclick = openCheck; marks.push(b); }
  if (memory && n.Missing) { const b = el("button", "", T.wrongred); b.type = "button"; b.onclick = openCheck; marks.push(b); }
  $("legend").replaceChildren(...marks);
  $("copylist").disabled = $("savelist").disabled = !all.length; $("savelist").title = $("savelist").ariaLabel = T.savelist; if (!copying) label("copylist", T.copylist);
}
// ปลั๊กอินไม่ซ้ำ พร้อมจำนวนครั้งที่ใช้ และไฟล์ที่ใช้ (files: ไฟล์ -> ใช้กี่ครั้งในไฟล์นั้น)
const RANK = ["Missing", "Other", "Unknown", "Found", "Stock"];
function tally(sel, list) {
  const use = new Set(list), out = new Map();
  for (const i of sel) if (i.ok) for (const p of i.plugins) {
    if (!use.has(p)) continue;
    const key = p.vendor + "|" + p.name, x = out.get(key) || {name: p.name, vendor: p.vendor, state: p.state, n: 0, files: new Map()};
    if (RANK.indexOf(p.state) >= 0 && RANK.indexOf(p.state) < RANK.indexOf(x.state)) x.state = p.state;
    x.n++; x.files.set(i, (x.files.get(i) || 0) + 1); out.set(key, x);
  }
  return [...out.values()];
}
// เช็กเครื่องแล้ว: แบ่งตามสถานะ ตัวที่ไม่เจออยู่บนสุด / ยังไม่เช็ก: แบ่งตามค่าย
function sections(used) {
  const g = new Map(), add = (k, p) => g.has(k) ? g.get(k).push(p) : g.set(k, [p]);
  if (memory) for (const s of RANK) for (const p of used) { if (p.state === s) add(T.state[s], p); }
  else for (const p of used) add(p.vendor, p);
  for (const l of g.values()) l.sort((a, b) => b.files.size - a.files.size || a.name.localeCompare(b.name));
  return g;
}
let copying = false;
$("tabslots").onclick = () => { summary = false; select(); };
$("tabsum").onclick = () => { summary = true; select(); };
$("hide").onchange = select;
// ข้อความที่คัดลอก / ไฟล์ .txt (รูปแบบเดียวกับโปรแกรม): รายไฟล์ก่อน แล้วปิดท้ายด้วยสรุปแยกตามค่าย
function listing() {
  const sel = picked().filter(i => i.ok), out = [], hide = summary && $("hide").checked, g = new Map(); let n = 0;
  for (const i of sel) {
    out.push(i.name, "FL Studio " + (i.version || "—"), i.project ? T.tabplugins : T.slots);
    for (const p of [...i.plugins].sort((a, b) => a.slot - b.slot)) {
      if (hide && p.state === "Stock") continue;
      out.push(`${p.slot}. ${p.name}${T.state[p.state] ? ` (${T.state[p.state]})` : ""}`); n++;
      const names = g.get(p.vendor) || new Map(); g.set(p.vendor, names.set(p.name, (names.get(p.name) || 0) + 1));
    }
    out.push("");
  }
  out.push(T.sum, T.totals(n, [...g.values()].reduce((a, x) => a + x.size, 0), g.size)); if (hide) out.push(T.hidden);
  for (const [vendor, names] of g) out.push("", `${vendor} (${[...names.values()].reduce((a, c) => a + c, 0)})`, ...[...names].map(([x, c]) => "  " + x + (c > 1 ? ` ×${c}` : "")));
  return out;
}
$("savelist").onclick = () => {
  const sel = picked().filter(i => i.ok); if (!sel.length) return;
  const name = sel.length === 1 ? sel[0].name.replace(/\.[^.]+$/, "") : `${sel.length} files`;
  saveAs(`${name} - plugins.txt`, "\ufeff" + listing().join("\r\n") + "\r\n", "text/plain;charset=utf-8");
};
$("copylist").onclick = async () => {
  const out = listing();
  try { await navigator.clipboard.writeText(out.join("\n")); copying = true; label("copylist", T.copiedlist); setTimeout(() => { copying = false; select(); }, 1400); } catch (e) { console.error(e); }
};

// ---------- เอาออกจากตาราง / เลิกทำ
function forgetOld() { if (undoable) for (const i of undoable.items) if (!items.includes(i)) call("remove", i.id); undoable = null; }
function drop(gone) {
  forgetOld(); undoable = {items, chosen, multi}; const out = new Set(gone);
  items = items.filter(i => !out.has(i)); chosen = new Set(); summary = false; if (!items.length) { last = null; $("find").value = ""; }
  render(); toast(T.removed(gone.length), {undo: true});
}
$("remove").onclick = () => { const sel = picked(); sel.length ? drop(sel) : toast(items.length ? T.selectfirst : T.isempty); };
$("clear").onclick = () => items.length ? drop(items) : toast(T.isempty);
$("undo").onclick = () => { if (!undoable || busy) return; const back = undoable, now = new Set(back.items); items = [...back.items, ...items.filter(i => !now.has(i))]; chosen = back.chosen; multi = back.multi; summary = chosen.size > 1; undoable = null; toast(); render(); refresh().then(select); };
addEventListener("keydown", e => {
  if (e.target.matches("input,select") || $("dlg").open || $("vdlg").open || busy) return;
  if (e.key === "Delete") $("remove").click();
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a" && items.length) { e.preventDefault(); chosen = new Set(shown().map(i => i.id)); summary = chosen.size > 1; if (summary) multi = true; render(); }
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && undoable) { e.preventDefault(); $("undo").click(); }
});
$("find").oninput = render;

// ---------- ใส่ไฟล์
const usable = f => /\.(fst|flp)$/i.test(f.name);
function addFiles(list, folder) { queue = queue.then(() => addNow(list, folder)).catch(e => { console.error(e); busy = ""; render(); }); return queue; }
async function addNow(list, folder) {
  forgetOld(); toast(); last = null; $("find").value = ""; items.forEach(i => delete i.result);
  const good = list.filter(usable), key = f => [f.name, f.size, f.lastModified].join("|"), known = new Set(items.map(i => i.key));
  let added = 0, firstNew = null;
  for (const [n, f] of good.entries()) {
    if (known.has(key(f))) continue;
    known.add(key(f)); busy = T.reading(n + 1, good.length); $("go").disabled = true; label("go", busy);
    const i = {id: nextId++, key: key(f), name: f.name};
    try {
      const bytes = new Uint8Array(await f.arrayBuffer());
      Object.assign(i, await call("add", i.id, f.name, bytes, lang));
      if (i.ok) i.plugins = await call("plugin_list", i.id);
    } catch (e) { i.ok = false; i.error = e.message; }
    items.push(i); added++; firstNew = firstNew || i;
  }
  busy = "";
  const other = folder ? 0 : list.length - good.length;
  if (firstNew && !multi) { chosen = new Set([firstNew.id]); summary = false; }
  if (other) toast(T.skipped(other)); else if (!good.length) toast(T.empty); else if (!added) toast(T.dup);
  render();
}
async function walk(entry, out, depth = 0) {   // โฟลเดอร์ที่ลากมาวาง ข้าม Backup ที่ FL เก็บ autosave
  if (entry.isFile) return out.push(await new Promise((a, b) => entry.file(a, b)));
  if (depth && entry.name.toLowerCase() === "backup") return;
  const reader = entry.createReader();
  for (;;) { const part = await new Promise((a, b) => reader.readEntries(a, b)); if (!part.length) break; for (const e of part) await walk(e, out, depth + 1); }
}
addEventListener("dragover", e => { e.preventDefault(); $("drop").classList.add("over"); });
addEventListener("dragleave", e => { if (!e.relatedTarget) $("drop").classList.remove("over"); });
addEventListener("drop", async e => {
  e.preventDefault(); $("drop").classList.remove("over");
  const entries = [...e.dataTransfer.items].map(x => x.webkitGetAsEntry && x.webkitGetAsEntry()).filter(Boolean), plain = [...e.dataTransfer.files];
  if (!entries.length) return plain.length && addFiles(plain);
  const out = []; for (const x of entries) await walk(x, out).catch(console.error);
  addFiles(out, entries.some(x => x.isDirectory));
});
$("pick").onclick = () => $("files").click();
$("pickdir").onclick = () => $("folder").click();
$("files").onchange = e => { addFiles([...e.target.files]); e.target.value = ""; };
$("folder").onchange = e => { addFiles([...e.target.files].filter(f => !/\/backup\//i.test(f.webkitRelativePath.replace(/^[^/]*/, ""))), true); e.target.value = ""; };

// ---------- แปลง
function saveAs(name, data, type) {
  const a = el("a"); a.href = URL.createObjectURL(new Blob([data], {type})); a.download = name;
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}
const download = () => saveAs(last.name, last.data, "application/octet-stream");
$("go").onclick = async () => {
  if (busy) return;
  const list = todo(); if (!list.length) return;
  busy = T.busy; last = null; toast(); render();
  try {
    const out = await call("convert", JSON.stringify(list.map(i => i.id)), $("target").value, lang, $("cver").value, $("cbuild").value);
    for (const r of out.results) items.find(i => i.id === r.id).result = r;
    const ok = out.results.filter(r => r.ok).length, bad = out.results.length - ok;
    if (ok) { last = {name: out.name, data: out.data}; download(); }
    toast([ok && T.done(ok, out.name), bad && T.failed(bad)].filter(Boolean).join("\n"), {bad: !!bad});
  } catch (e) { console.error(e); toast(e.message, {bad: true}); }
  busy = ""; render();
};
$("again").onclick = download;
// ---------- เวอร์ชั่นปลายทาง
let own = null, ownBuild = false, ownAsk = 0;   // own = {version, text} จากเลขที่พิมพ์เอง (null = ใช้ไม่ได้)
const aim = () => $("target").value === "custom" ? own ? own.version : "" : $("target").value;
async function ownInfo() {
  const mine = ++ownAsk, r = $("target").value === "custom" ? await call("custom_info", $("cver").value, $("cbuild").value, lang) : null;
  if (mine === ownAsk) own = r;
}
function splitVersion() {   // เลขเต็ม 25.1.4.4951: 3 ตัวแรกคือเวอร์ชั่น ตัวที่ 4 คือ build
  const p = $("cver").value.trim().split("."); if (p.length !== 4) return false;
  $("cver").value = p.slice(0, 3).join("."); $("cbuild").value = p[3]; return true;
}
async function retarget() { store.set("target", $("target").value); if ($("target").value === "custom") store.set("own", [$("cver").value, $("cbuild").value]); last = null; toast(); items.forEach(i => delete i.result); await ownInfo(); render(); }
let before = "";
$("target").onfocus = () => { before = $("target").value; };
$("target").onchange = () => {   // กำหนดเอง: เริ่มจากเลขของรุ่นที่เลือกอยู่ก่อน
  if ($("target").value === "custom" && before && before !== "custom") { $("cver").value = before; $("cbuild").value = ""; ownBuild = false; splitVersion(); }
  before = $("target").value; retarget();
};
$("cver").onchange = () => { if (!splitVersion() && !ownBuild) $("cbuild").value = ""; retarget(); };
$("cbuild").onchange = () => { ownBuild = !!$("cbuild").value.trim(); retarget(); };
for (const id of ["cver", "cbuild"]) $(id).oninput = () => ownInfo().then(render);
[$("cver").value, $("cbuild").value] = store.get("own") || ["", ""]; ownBuild = !!$("cbuild").value;
$("verhelp").onclick = () => $("vdlg").showModal();
$("vclose").onclick = () => $("vdlg").close();
$("vdlg").onclick = e => { if (e.target === $("vdlg")) $("vdlg").close(); };

// ---------- เช็กปลั๊กอินในเครื่อง
const INSIDE = [[], ["Installed"], ["Plugin database", "Installed"], ["Presets", "Plugin database", "Installed"], ["FL Studio", "Presets", "Plugin database", "Installed"], ["Image-Line", "FL Studio", "Presets", "Plugin database", "Installed"]];
async function nfoFrom(dir, out, depth = 0) {
  for await (const h of dir.values()) {
    if (h.kind === "directory") { if (depth < 5) await nfoFrom(h, out, depth + 1); }
    else if (h.name.toLowerCase().endsWith(".nfo")) out.push(await h.getFile());
  }
}
async function findInstalled(root) {
  for (const path of INSIDE.slice(1)) {
    try { let d = root; for (const p of path) d = await d.getDirectoryHandle(p); return d; } catch { /* ลองที่ถัดไป */ }
  }
  if (root.name.toLowerCase() === "installed") return root;
  // เลือกโฟลเดอร์อื่นที่ครอบอยู่: หาต่อให้ แต่จำกัดไว้ไม่ให้ค้นทั้งไดรฟ์
  let level = [root], left = 400;
  for (let depth = 0; depth < 5; depth++) {
    const next = [];
    for (const d of level) {
      try {
        for await (const h of d.values()) {
          if (h.kind !== "directory") continue;
          if (h.name.toLowerCase() === "plugin database") { try { return await h.getDirectoryHandle("Installed"); } catch { /* ไม่ใช่อันนี้ */ } }
          if (left-- > 0) next.push(h);
        }
      } catch { /* โฟลเดอร์ที่เปิดไม่ได้ */ }
    }
    level = next;
  }
  return null;
}
// โฟลเดอร์ปลั๊กอินทั่วไป (เช่นที่ลง VST ไว้เอง) อ่านแค่ชื่อไฟล์
const PLUGIN = /\.(dll|vst3|clap)$/i;
async function pluginNames(dir, out = new Set(), left = {n: 30000}, depth = 0) {
  try {
    for await (const h of dir.values()) {
      if (left.n-- < 0) break;
      if (PLUGIN.test(h.name)) out.add(h.name.toLowerCase()); else if (h.kind === "directory" && depth < 8) await pluginNames(h, out, left, depth + 1);
    }
  } catch (e) { if (!depth) throw e; }
  return out;
}
const names = () => [...new Set((memory ? memory.folders : []).flatMap(f => f.names))];
const newest = () => memory ? Math.max(0, ...memory.folders.filter(f => f.fl).map(f => f.newest || 0)) : 0;
// FL เขียนรายชื่อใหม่ทุกครั้งที่สแกน ถ้าเก่ากว่า 60 วันอาจเป็นชุดที่เลิกใช้แล้ว (เช่น ย้าย User data folder ไปที่อื่น)
function outdated() { return !!newest() && Date.now() - newest() > 60 * 864e5; }
const share = () => call("set_installed", JSON.stringify(names()), !!memory && memory.folders.some(f => f.fl));
async function remember() { if (memory && !memory.folders.length) memory = null; store.set("installed", memory); await share(); await refresh(); }
async function fromFL(list) { return {fl: true, names: await call("read_list", JSON.stringify(await Promise.all(list.map(f => f.text())))), newest: Math.max(...list.map(f => f.lastModified))}; }
async function readRoot(root) {   // {fl, names, newest} หรือ null ถ้าไม่มีอะไรเกี่ยวกับปลั๊กอิน
  const d = await findInstalled(root), nfo = []; if (d) await nfoFrom(d, nfo);
  const list = nfo.length ? await fromFL(nfo) : null; if (list && list.names.length) return list;
  const found = [...await pluginNames(root)].sort(); return found.length ? {fl: false, names: found} : null;
}
async function keep(id, name, found) {
  if (!found) return missed();
  memory = memory || {folders: []}; const f = {id, name, ...found}, at = memory.folders.findIndex(x => x.id === id);
  at < 0 ? memory.folders.push(f) : memory.folders[at] = f; memory.at = Date.now(); await remember();
  if (outdated() || memory.folders.length > 1) return;   // เปิดหน้าต่างค้างไว้ให้เห็นคำเตือน / รายการโฟลเดอร์
  $("dlg").close(); toast(items.length ? T.checkdone : T.checkadd);
}
async function takeOut(f) { memory.folders = memory.folders.filter(x => x !== f); await kept("delete", f.id); say("checksay"); await remember(); render(); }
async function refresh() { for (const i of items) if (i.ok) i.plugins = await call("plugin_list", i.id); }
async function checking(work) {
  say("checksay"); busy = T.checking; render();
  try { await work(); } catch (e) { console.error(e); say("checksay", T.nonfo); }
  busy = ""; render();
}
// จำโฟลเดอร์ที่เลือกไว้ในเบราว์เซอร์นี้ (IndexedDB) ครั้งหน้ากดเช็กใหม่ได้เลยไม่ต้องเลือกซ้ำ
function kept(mode, key, value) {
  return new Promise(done => {
    const open = indexedDB.open("fst", 1); open.onupgradeneeded = () => open.result.createObjectStore("kv"); open.onerror = () => done(null);
    open.onsuccess = () => {
      const db = open.result, tx = db.transaction("kv", mode === "get" ? "readonly" : "readwrite"), kv = tx.objectStore("kv");
      let q; try { q = mode === "get" ? kv.get(key) : mode === "put" ? kv.put(value, key) : kv.delete(key); } catch (e) { console.warn(e); }
      tx.oncomplete = () => { db.close(); done(q && mode === "get" ? q.result || null : null); }; tx.onerror = tx.onabort = () => { db.close(); done(null); };
    };
  });
}
const WIN = /Win/.test(navigator.platform);
// สองที่ที่คนส่วนใหญ่เก็บ เว็บเลือกได้ทีละที่ ไม่เจอที่แรกจึงสลับไปอีกที่ให้เอง (shell:Personal = โฟลเดอร์ Documents ที่วินโดวส์ตั้งไว้)
const SPOTS = ["shell:Personal\\Image-Line", "%OneDrive%\\เอกสาร\\Image-Line"];
let spot = 0, trying = false, gone = new Set();
function missed() {
  if (!trying || memory) return say("checksay", T.nonfo);
  gone.add(spot); const next = SPOTS.findIndex((_, n) => !gone.has(n));
  spot = Math.max(next, 0); say("checksay", next < 0 ? T.allspots : T.nextspot(T.places[next])); render();
}
async function pickRoot() {   // null = ผู้ใช้กดยกเลิก
  try { return await showDirectoryPicker({id: "fldata", startIn: "documents", mode: "read"}); }
  catch (e) { if (e.name !== "AbortError") { console.warn(e); $("nfo").click(); return; } return null; }
}
async function chooseDir(old) {   // old = โฟลเดอร์เดิมในรายการที่เลือกใหม่แทน
  if (!window.showDirectoryPicker) return $("nfo").click();
  const root = await pickRoot(); if (!root) { if (root === null && trying && !memory) missed(); return; }
  await checking(async () => {
    let id = old ? old.id : "d" + Date.now();   // เลือกโฟลเดอร์เดิมซ้ำ = อ่านใหม่ ไม่เพิ่มแถว
    if (!old) for (const f of memory ? memory.folders : []) { const h = await kept("get", f.id); if (h && await h.isSameEntry(root)) id = f.id; }
    const found = await readRoot(root); if (found) await kept("put", id, root); await keep(id, root.name, found);
  });
}
// ask = ผู้ใช้กดเอง จึงขออนุญาตได้ ตอนเปิดเว็บจะอ่านเฉพาะโฟลเดอร์ที่เบราว์เซอร์ยังอนุญาตอยู่
async function rescan(ask) {
  if (!memory || !window.showDirectoryPicker) return;
  let stale = 0, fresh = 0;
  for (const f of [...memory.folders]) {
    try {
      const h = await kept("get", f.id); if (!h) { stale++; continue; }
      const ok = await h.queryPermission({mode: "read"}) === "granted" || ask && await h.requestPermission({mode: "read"}) === "granted";
      const found = ok && await readRoot(h); if (!found) { stale++; continue; }
      Object.assign(f, found); fresh++;
    } catch (e) { console.warn(e); stale++; }
  }
  if (!memory) return;
  if (fresh) { memory.at = Date.now(); await remember(); }
  if (ask) { if (stale) say("checksay", T.stale); else if (!outdated()) { $("dlg").close(); toast(T.checkdone); } } else if (fresh) render();
}
$("check").onclick = async () => {
  trying = WIN && !memory; if (trying) navigator.clipboard.writeText(SPOTS[spot]).catch(console.warn);
  if (!memory) return chooseDir();
  for (const f of memory.folders) if (!await kept("get", f.id)) return chooseDir(f);   // จำรายชื่อไว้ แต่เบราว์เซอร์ไม่ได้จำโฟลเดอร์
  return checking(() => rescan(true));
};
$("otherdir").onclick = () => { trying = false; return chooseDir(); };
$("nfo").onchange = e => {   // เบราว์เซอร์ที่เปิดโฟลเดอร์แบบจำไว้ไม่ได้ (Firefox, Safari)
  const all = [...e.target.files]; e.target.value = ""; if (!all.length) return;
  const root = all[0].webkitRelativePath.split("/")[0], nfo = all.filter(f => /(^|\/)installed\/.*\.nfo$/i.test(f.webkitRelativePath));
  checking(async () => {
    let found = nfo.length ? await fromFL(nfo) : null;
    if (!found || !found.names.length) { const list = new Set(all.flatMap(f => f.webkitRelativePath.split("/").slice(1).filter(x => PLUGIN.test(x)).map(x => x.toLowerCase()))); found = list.size ? {fl: false, names: [...list].sort()} : null; }
    await keep("n:" + root, root, found);
  });
};
$("lang").onclick = () => { lang = lang === "th" ? "en" : "th"; store.set("lang", lang); toast(); say("checksay"); render(); ownInfo().then(render); };
function openCheck() { spot = 0; gone.clear(); render(); say("checksay"); $("dlg").showModal(); }
$("opencheck").onclick = openCheck;
$("close").onclick = () => $("dlg").close();
$("dlg").onclick = e => { if (e.target === $("dlg")) $("dlg").close(); };
function theme(name) { document.documentElement.dataset.theme = name; $("theme").ariaChecked = String(name === "dark"); }
$("theme").onclick = () => { const n = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; store.set("theme", n); theme(n); };
theme(store.get("theme") === "light" ? "light" : "dark");

memory = store.get("installed");
if (memory && !memory.folders) memory = {at: memory.at, folders: [{id: "dir", name: "FL Studio", fl: true, names: memory.names, newest: memory.newest}]};   // ข้อมูลที่จำไว้จากเว็บรุ่นก่อน
document.querySelector(".wave").innerHTML = Array.from({length: 9}, (_, k) => {
  let d = ""; for (let x = 0; x <= 1200; x += 20) d += (x ? "L" : "M") + x + " " + (38 + Math.sin(x / 170 + k * .35) * (8 + k * 3)).toFixed(1);
  return `<path d="${d}"/>`;
}).join("");
render();
