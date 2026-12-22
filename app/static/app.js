import emoji from "./emoji.js";

const $ = id => document.getElementById(id);
const {public: isPublic} = await (await fetch("/config")).json();
let pairing = null;  // set in public mode, where this tab owns the printer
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
  $("dims").textContent = `${width_mm} × ${height_mm} mm` + (height_mm > 12 ? ", printed area 12 mm high" : "");
  $("paper").style.aspectRatio = `${width_mm} / ${Math.min(height_mm, 12)}`;
}

function size() {
  const [w, h] = $("size").value === "custom" ? [$("w").value, $("h").value] : $("size").value.split("x");
  return {width_mm: Number(w), height_mm: Number(h)};
}
function label() {
  return {text: $("text").value, qr: $("qr").value, image, ...size(), align: $("form").elements.align.value,
          font_size: $("font").value ? Number($("font").value) : null, dither: $("dither").checked};
}

async function saveSettings(s) {
  if (!isPublic) return call("/api/settings", send("PUT", s));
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
    $("preview").hidden = true; $("empty").hidden = false; $("paper").classList.remove("stale"); say(""); return;
  }
  try {
    const blob = await (await call("/api/preview", send("POST", data))).blob();
    if (mine !== sequence) return;
    URL.revokeObjectURL($("preview").src);
    $("preview").src = URL.createObjectURL(blob);
    $("preview").hidden = false; $("empty").hidden = true; $("paper").classList.remove("stale");
    valid = true; if (!printing) say("");
  } catch (e) {
    if (mine === sequence) { say(e.message, true); $("paper").classList.add("stale"); }  // the old preview no longer matches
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
function step(by) { $("copies").value = Math.min(50, Math.max(1, (Number($("copies").value) || 1) + by)); refresh(); }
$("fewer").onclick = () => step(-1);
$("more").onclick = () => step(1);
$("form").addEventListener("submit", async e => {
  e.preventDefault();
  if (printing || !valid) return;
  printing = true; refresh(); say("Printing…");
  try {
    const data = {...label(), copies: Number($("copies").value), density: Number($("density").value)};
    if (isPublic) {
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
    $("devices").textContent = found.length ? "" : "Nothing found. Turn the printer on and close the NIIMBOT phone app.";
    for (const d of found) {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = `${d.name} (${d.address}, ${d.rssi} dBm)`;
      b.onclick = async () => {
        try { await call("/api/settings", send("PUT", {printer: d.address})); $("devices").textContent = ""; $("target").textContent = d.address; check(); }
        catch (e) { $("devices").textContent = e.message; }
      };
      $("devices").append(b);
    }
  } catch (e) { $("devices").textContent = e.message; }
  $("scan").disabled = false;
};
try {
  const s = await loadSettings(), value = `${s.width_mm}x${s.height_mm}`;
  $("size").value = [...$("size").options].some(o => o.value === value) ? value : "custom";
  $("w").value = s.width_mm; $("h").value = s.height_mm; $("density").value = s.density;
  showSize(); refresh();
  if (isPublic) {
    $("printerPanel").hidden = true; $("pairPanel").hidden = false;
    pairing = (await import("/static/pair.js")).start({
      show, say, settings: () => ({...size(), density: Number($("density").value)}),
    });
  } else {
    $("target").textContent = s.printer;
    show(await (await call("/api/status")).json());
  }
} catch (e) { say(e.message, true); }
