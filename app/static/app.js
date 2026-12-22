import emoji from "./emoji.js";
import {copy} from "./copy.js";

const DOTS = 8;  // per mm
const $ = id => document.getElementById(id);
const {public: isPublic, bluetooth} = await (await fetch("/config")).json();
let pairing = null;  // set when this tab can own the printer: always in public mode
let fontSize = null, move = {x: 0, y: 0}, shown = null;  // text: chosen size (null fits), offset in mm, and what the server drew
let lastSize = null, rollName = null;
let image = "", timer, sequence = 0, valid = false, printing = false;

async function call(path, options = {}) {
  const headers = {"Content-Type": "application/json"};
  const token = localStorage.getItem("token");
  if (token) headers.Authorization = "Bearer " + token;
  const res = await fetch(path, {...options, headers});
  if (res.status === 401) {
    const entered = prompt("Access token");
    if (!entered) throw new Error("Access token required");
    localStorage.setItem("token", entered);
    return call(path, options);
  }
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || "Request failed (" + res.status + ")");
  return res;
}
const send = (method, data) => ({method, body: JSON.stringify(data)});
function say(text, bad = false) { $("message").textContent = text; $("message").classList.toggle("bad", bad); }
function refresh() {
  const n = Number($("copies").value);
  $("print").disabled = printing || !valid;
  $("print").textContent = n > 1 ? `Print ${n} labels` : "Print";
  $("fewer").disabled = n <= 1; $("more").disabled = n >= 50;
}
function showSize() {
  const {width_mm, height_mm} = size();
  $("custom").hidden = $("size").value !== "custom";
  $("dims").textContent = `${width_mm} × ${height_mm} mm` + (height_mm > 12 ? ", printed area 12 mm high" : "") + (rollName ? ` · ${rollName}` : "");
  $("paper").style.aspectRatio = `${width_mm} / ${Math.min(height_mm, 12)}`;
}

function size() {
  const [w, h] = $("size").value === "custom" ? [$("w").value, $("h").value] : $("size").value.split("x");
  return {width_mm: Number(w), height_mm: Number(h)};
}
function label() {
  return {text: $("text").value, qr: $("qr").value, image, ...size(), align: $("form").elements.align.value,
          font_size: fontSize, text_x: move.x, text_y: move.y, dither: $("dither").checked};
}

// Printer connected to this tab: name its roll, and take over the size of a new one.
async function identify(barcode) {
  const info = await (await call("/api/label?barcode=" + encodeURIComponent(barcode))).json();
  if (info?.width_mm && localStorage.getItem("roll") !== barcode) {
    localStorage.setItem("roll", barcode);
    setSize(info.width_mm, info.height_mm);
    await saveSettings({...size(), density: Number($("density").value)});
    say(`Detected ${info.name ?? "the label"}: size set to ${info.width_mm} × ${info.height_mm} mm.`);
  }
  return info?.name ?? null;
}
async function saveSettings(s) {
  if (!isPublic) { await call("/api/settings", send("PUT", s)); pairing?.settingsChanged(); return; }
  localStorage.setItem("settings", JSON.stringify(s));
  pairing.settingsChanged();
}
async function loadSettings() {
  const defaults = {width_mm: 40, height_mm: 12, density: 2};
  if (!isPublic) return (await call("/api/settings")).json();
  try { return {...defaults, ...JSON.parse(localStorage.getItem("settings"))}; } catch { return defaults; }
}

async function preview() {
  const mine = ++sequence, data = label();
  valid = false; refresh();
  if (!data.text.trim() && !data.qr && !data.image) {
    shown = null; showText(); $("preview").hidden = true; $("empty").hidden = false; $("paper").classList.remove("stale"); say(""); return;
  }
  try {
    const res = await call("/api/preview", send("POST", data)), blob = await res.blob();
    if (mine !== sequence) return;
    URL.revokeObjectURL($("preview").src);
    $("preview").src = URL.createObjectURL(blob);
    $("preview").hidden = false; $("empty").hidden = true; $("paper").classList.remove("stale");
    await $("preview").decode().catch(() => {});
    const box = res.headers.get("X-Text-Box");
    shown = box && {box: box.split(",").map(Number), size: Number(res.headers.get("X-Text-Size"))};
    if (box) {  // the server stops the text at the label's edge, so forget the part of the move it could not make
      const [x, y] = res.headers.get("X-Text-Move").split(",").map(Number);
      move.x += x / DOTS - data.text_x; move.y += y / DOTS - data.text_y;
    }
    lastSize = fontSize; showText();
    valid = true; if (!printing) say("");
  } catch (e) {
    if (mine === sequence && fontSize !== null && fontSize !== lastSize && e.message.startsWith("Text does not fit")) {
      fontSize = lastSize;  // a size change went too far: go back to the last one that worked
      await preview(); say("That is as large as the text can be on this label.");
      return;
    }
    if (mine === sequence) { shown = null; showText(); say(e.message, true); $("paper").classList.add("stale"); }  // the old preview no longer matches
  }
  refresh();
}
function changed() { valid = false; refresh(); clearTimeout(timer); timer = setTimeout(preview, 250); }

function show(s) {
  $("target").textContent = s.printer;
  const parts = [s.busy ? "Busy" : s.connected ? "Connected" : "Not connected"];
  if (s.battery_percent != null) parts.push("battery " + s.battery_percent + "%");
  if (s.labels_remaining != null) parts.push(s.labels_remaining + " labels left");
  $("state").textContent = parts.join(" · ");
  $("state").classList.toggle("on", Boolean(s.connected));
  rollName = s.label_name ?? null; showSize();
  if (s.label_changed) { setSize(...s.size); say(`Detected ${s.label_name ?? "the label"}: size set to ${s.size[0]} × ${s.size[1]} mm.`); }
}
function setSize(w, h) {
  const value = `${w}x${h}`;
  $("size").value = [...$("size").options].some(o => o.value === value) ? value : "custom";
  $("w").value = w; $("h").value = h;
  showSize(); changed();
}
async function check() {
  $("check").disabled = true; $("devices").textContent = ""; $("state").textContent = "Connecting…";
  try { show(await (await call("/api/status?live=1")).json()); }
  catch (e) { $("state").textContent = "Not connected"; $("state").classList.remove("on"); $("devices").textContent = e.message; }
  $("check").disabled = false;
}

$("form").addEventListener("input", e => {
  if (e.target.id === "image") return;
  if (e.target.id === "copies") return refresh();
  if (e.target.id === "font") { fontSize = Number($("font").value); $("fontLabel").textContent = `Text size: ${fontSize}`; }
  if (e.target.name === "align") move.x = 0;
  if (e.target.id === "size") {
    if ($("size").value === "custom") { $("w").value ||= 40; $("h").value ||= 12; }
  }
  showSize();
  if (["size", "w", "h", "density"].includes(e.target.id))
    saveSettings({...size(), density: Number($("density").value)}).catch(err => say(err.message, true));
  if (e.target.id !== "density") changed();
});
function useImage(file) {
  if (!file?.type.startsWith("image/")) return;
  if (file.size > (isPublic ? 2e6 : 5e6)) return say(`Choose an image under ${isPublic ? 2 : 5} MB`, true);
  const reader = new FileReader();
  reader.onload = () => {
    image = $("thumb").src = reader.result;
    $("imageOptions").hidden = false; $("pickImage").textContent = "Change image";
    changed();
  };
  reader.readAsDataURL(file);
}
$("pickImage").onclick = () => $("image").click();
$("image").addEventListener("change", () => { useImage($("image").files[0]); $("image").value = ""; });
$("clearImage").onclick = () => {
  image = ""; $("thumb").removeAttribute("src");
  $("imageOptions").hidden = true; $("pickImage").textContent = "Add image";
  changed();
};
document.addEventListener("paste", e => {
  const file = [...e.clipboardData.files].find(f => f.type.startsWith("image/"));
  if (file) { e.preventDefault(); useImage(file); }
});
$("form").addEventListener("dragover", e => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); $("form").classList.add("drop"); } });
$("form").addEventListener("dragleave", e => { if (!$("form").contains(e.relatedTarget)) $("form").classList.remove("drop"); });
$("form").addEventListener("drop", e => {
  $("form").classList.remove("drop");
  if (e.dataTransfer.files.length) { e.preventDefault(); useImage(e.dataTransfer.files[0]); }
});

$("qrToggle").onclick = () => {
  const open = $("qrField").hidden;
  $("qrField").hidden = !open;
  $("qrToggle").textContent = open ? "Remove QR code" : "Add QR code";
  $("qrToggle").setAttribute("aria-expanded", open);
  if (open) $("qr").focus();
  else if ($("qr").value) { $("qr").value = ""; changed(); }
};
$("emojiToggle").onclick = () => {
  const panel = $("emojiPanel"), open = panel.hidden;
  if (!panel.childElementCount) for (const [title, list] of emoji) {
    const heading = document.createElement("h3"), grid = document.createElement("div");
    heading.textContent = title;
    for (const e of list.split(" ")) {
      const b = document.createElement("button");
      b.type = "button"; b.setAttribute("aria-label", e);
      b.textContent = e.replace("\uFE0F", "");  // show the black and white shape that prints
      b.onclick = () => {
        const t = $("text");
        if (t.value.length + e.length > 500) return;
        t.setRangeText(e, t.selectionStart, t.selectionEnd, "end");
        changed();
      };
      grid.append(b);
    }
    panel.append(heading, grid);
  }
  panel.hidden = !open;
  $("emojiToggle").setAttribute("aria-expanded", open);
  $("emojiToggle").textContent = open ? "Close emoji" : "Add emoji";
};
// --- moving and resizing the text on the preview ---------------------------
const clamp = (v, low, high) => Math.min(high, Math.max(low, v));
function showText() {
  $("textBox").hidden = $("dragHint").hidden = !shown;
  if (shown) {
    const [x, y, w, h] = shown.box, img = $("preview"), set = (k, v, total) => { $("textBox").style[k] = `${v / total * 100}%`; };
    set("left", x, img.naturalWidth); set("width", w, img.naturalWidth);
    set("top", y, img.naturalHeight); set("height", h, img.naturalHeight);
    $("font").value = shown.size;
  }
  $("fontLabel").textContent = fontSize === null ? "Text size: fits the label" : `Text size: ${fontSize}`;
  $("resetText").disabled = fontSize === null && !move.x && !move.y;
}
function moveBy(dx, dy) {  // in dots, kept on the label
  const [x, y, w, h] = shown.box, img = $("preview");
  dx = clamp(Math.round(dx), -x, img.naturalWidth - x - w); dy = clamp(Math.round(dy), -y, img.naturalHeight - y - h);
  move.x += dx / DOTS; move.y += dy / DOTS;
  shown = {...shown, box: [x + dx, y + dy, w, h]};
}
$("textBox").addEventListener("pointerdown", e => {
  if (!shown || e.button) return;
  e.preventDefault(); $("textBox").focus({preventScroll: true});
  const box = $("textBox"), start = shown, resizing = e.target === $("grip"), scale = $("preview").naturalWidth / $("preview").clientWidth;
  const [x, y, w, h] = start.box, W = $("preview").naturalWidth, H = $("preview").naturalHeight;
  let dx = 0, dy = 0, size = start.size;
  box.setPointerCapture(e.pointerId); box.classList.add("active");
  const drag = ev => {
    dx = (ev.clientX - e.clientX) * scale; dy = (ev.clientY - e.clientY) * scale;
    if (resizing) {
      const factor = Math.max((w + dx) / w, (h + dy) / h);
      size = clamp(Math.round(start.size * factor), 8, 96);
      box.style.width = `${w * size / start.size / W * 100}%`; box.style.height = `${h * size / start.size / H * 100}%`;
    } else {
      box.style.left = `${clamp(x + dx, 0, W - w) / W * 100}%`; box.style.top = `${clamp(y + dy, 0, H - h) / H * 100}%`;
    }
  };
  const stop = ev => {
    box.removeEventListener("pointermove", drag); box.removeEventListener("pointerup", stop); box.removeEventListener("pointercancel", stop);
    box.classList.remove("active");
    if (ev.type === "pointercancel" || shown !== start) return showText();
    if (resizing && size !== start.size) fontSize = size;
    else if (!resizing && (dx || dy)) moveBy(dx, dy);
    else return showText();
    changed();
  };
  box.addEventListener("pointermove", drag); box.addEventListener("pointerup", stop); box.addEventListener("pointercancel", stop);
});
$("textBox").addEventListener("keydown", e => {
  const step = {ArrowLeft: [-4, 0], ArrowRight: [4, 0], ArrowUp: [0, -4], ArrowDown: [0, 4]}[e.key];
  if (!shown || (!step && !["+", "=", "-"].includes(e.key))) return;
  e.preventDefault();
  if (step) { moveBy(...step); showText(); }
  else fontSize = clamp((fontSize ?? shown.size) + (e.key === "-" ? -2 : 2), 8, 96);
  changed();
});
$("resetText").onclick = () => { fontSize = null; move = {x: 0, y: 0}; changed(); };

function step(by) { $("copies").value = Math.min(50, Math.max(1, (Number($("copies").value) || 1) + by)); refresh(); }
$("fewer").onclick = () => step(-1);
$("more").onclick = () => step(1);
$("form").addEventListener("submit", async e => {
  e.preventDefault();
  if (printing || !valid) return;
  printing = true; refresh(); say("Printing…");
  try {
    const data = {...label(), copies: Number($("copies").value), density: Number($("density").value)};
    if (isPublic || pairing?.connected()) {
      const {copies, density, ...content} = data;
      await pairing.print(await (await call("/api/preview", send("POST", content))).blob(), copies, density);
      say(`Printed ${copies} label${copies > 1 ? "s" : ""}.`);
    } else {
      say((await (await call("/api/print", send("POST", data))).json()).message);
      show(await (await call("/api/status")).json());
    }
  } catch (err) { say(err.message, true); }
  printing = false; refresh();
});
$("check").onclick = check;
$("scan").onclick = async () => {
  $("scan").disabled = true; $("devices").textContent = "Scanning…";
  try {
    const found = await (await call("/api/scan")).json();
    const printers = found.filter(d => d.niimbot), others = found.filter(d => !d.niimbot);
    $("devices").textContent = printers.length ? "" : "No NIIMBOT printer found. Turn it on, move it closer and close the NIIMBOT phone app.";
    const more = document.createElement("details"), title = document.createElement("summary"), list = document.createElement("div");
    title.textContent = `Other Bluetooth devices (${others.length})`; list.className = "body"; more.append(title, list);
    for (const d of found) {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = `${d.name} (${d.address}, ${d.rssi > -70 ? "strong" : d.rssi > -85 ? "fair" : "weak"} signal)`;
      if (d.niimbot) {
        const badge = document.createElement("span");
        badge.className = d.supported ? "badge" : "badge off";
        badge.textContent = d.supported ? `NIIMBOT ${d.model}` : `NIIMBOT ${d.model ?? ""}, not supported`;
        b.append(badge);
      }
      b.onclick = async () => {
        try { await call("/api/settings", send("PUT", {printer: d.address})); $("devices").textContent = ""; $("target").textContent = d.address; check(); }
        catch (e) { $("devices").textContent = e.message; }
      };
      (d.niimbot ? $("devices") : list).append(b);
    }
    if (others.length) $("devices").append(more);
  } catch (e) { $("devices").textContent = e.message; }
  $("scan").disabled = false;
};
async function useBrowser(local) {
  $("printerPanel").hidden = true; $("pairPanel").hidden = false;
  pairing = (await import("/static/pair.js")).start({
    show, settings: () => ({...size(), density: Number($("density").value)}), identify, local,
  });
}
try {
  const s = await loadSettings();
  $("density").value = s.density;
  setSize(s.width_mm, s.height_mm); refresh();
  if (isPublic) {
    await useBrowser(false);
  } else {
    if (!bluetooth) await useBrowser(true);
    else if (navigator.bluetooth) { $("useBrowser").hidden = false; $("useBrowser").onclick = () => useBrowser(true); }
    const url = `${location.origin}/mcp`, auth = localStorage.getItem("token") ? ' --header "Authorization: Bearer <TOKEN>"' : "";
    $("privateUrl").value = url;
    $("mcpCommand").value = `claude mcp add --transport http niimbot ${url}${auth}`;
    $("copyPrivateUrl").onclick = async () => { $("mcpHint").textContent = await copy($("privateUrl")); };
    $("copyCommand").onclick = async () => { $("mcpHint").textContent = await copy($("mcpCommand")); };
    const remote = async (method = "GET") => {
      const {url} = await (await call("/api/remote", {method})).json();
      $("remoteLink").hidden = !url; $("secretUrl").value = url ?? "";
      $("remoteHint").textContent = url ? "Add this link in Claude as a custom connector. Anyone who has it can print."
        : "Off. To turn it on, run this in the niimbot-bridge folder, then reload the page: docker compose --profile remote up -d";
    };
    $("copySecret").onclick = async () => { $("remoteHint").textContent = await copy($("secretUrl")); };
    $("newSecret").onclick = () => {
      if (confirm("The current link stops working. Continue?")) remote("POST").catch(e => { $("remoteHint").textContent = e.message; });
    };
    remote().catch(e => { $("remoteHint").textContent = e.message; });
    $("mcpPanel").hidden = false;
    $("target").textContent = s.printer;
    show(await (await call("/api/status")).json());
  }
} catch (e) { say(e.message, true); }
