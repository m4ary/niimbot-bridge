// This tab talks to the printer over Web Bluetooth and takes MCP jobs from the server.
// The NIIMBOT protocol is niimbluelib's; see niimbluelib/VENDORED.md.
import {copy} from "./copy.js";

const $ = id => document.getElementById(id);

export function start({show, settings, identify, local = false}) {
  let lib, client, name = null, socket = null, retry = 1000, queue = Promise.resolve(), last = "", wakeLock = null;
  let barcode = null, labelName = null;
  let secret = localStorage.getItem("secret") || newSecret();

  function newSecret() {
    const bytes = crypto.getRandomValues(new Uint8Array(24));
    const value = btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_");
    localStorage.setItem("secret", value);
    return value;
  }
  const note = text => { $("pairMessage").textContent = text; };
  const connected = () => Boolean(client?.isConnected());

  function state() {
    const on = connected(), paper = on ? client.getRfidInfo().labelRfidInfo : null;
    const known = paper?.tagPresent && paper.allPaper >= 0;
    return {
      connected: on, printer: name, model: on ? client.getModelMetadata()?.model ?? null : null,
      battery_percent: on ? client.getPrinterInfo().batteryPercents ?? null : null,
      labels_remaining: known ? Math.max(0, paper.allPaper - paper.usedPaper) : null,
      labels_total: known ? paper.allPaper : null, label_name: known ? labelName : null, ...settings(),
    };
  }
  function readRoll() {
    const found = client.getRfidInfo().labelRfidInfo?.barCode || null;
    if (found && found !== barcode) {
      barcode = found; labelName = null;
      identify(found).then(name => { if (barcode === found) { labelName = name; update(); } })
        .catch(e => { barcode = null; console.warn("Label lookup failed", e); });
    }
    update();
  }
  function update() {
    const now = state(), text = JSON.stringify(now);
    show({...now, printer: name ?? "none"});
    $("connect").textContent = now.connected ? "Disconnect" : "Connect printer";
    if (text !== last && socket?.readyState === WebSocket.OPEN && now.width_mm >= 10 && now.height_mm >= 6) {
      socket.send(JSON.stringify({type: "state", state: now}));
      last = text;
    }
  }

  // --- printer -------------------------------------------------------------
  async function load() {
    if (lib) return;
    await new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = "/static/niimbluelib/niimbluelib.min.js";
      s.onload = resolve; s.onerror = () => reject(new Error("Could not load the printer library"));
      document.head.append(s);
    });
    lib = window.niimbluelib;
    client = new lib.NiimbotBluetoothClient();
    client.setHeartbeatInterval(5000);
    client.on("heartbeat", update);
    client.on("rfidinfofetched", readRoll);
    client.on("disconnect", () => { wakeLock?.release().catch(() => {}); wakeLock = null; update(); });
  }
  async function keepAwake() {
    try { wakeLock = await navigator.wakeLock?.request("screen"); } catch { /* optional */ }
  }
  async function toggle() {
    $("connect").disabled = true;
    try {
      if (connected()) { await client.disconnect(); note("Disconnected."); return; }
      note("Choose your printer…");
      const info = await client.connect(), meta = client.getModelMetadata();
      if (meta?.dpi !== 203 || meta.printDirection !== "left") {
        await client.disconnect();
        throw new Error(`${info.deviceName ?? "This printer"} is not supported; this page is made for the D110.`);
      }
      name = info.deviceName ?? meta.model;
      note(""); keepAwake(); openSocket();
    } catch (e) {
      note(e.name === "NotFoundError" ? "No printer chosen." : e.message);
    } finally { $("connect").disabled = false; update(); }
  }

  // One job at a time, whether it comes from this page or from MCP.
  function print(blob, copies, density) {
    const job = queue.then(() => printNow(blob, copies, density));
    queue = job.catch(() => {});
    return job;
  }
  async function printNow(blob, copies, density) {
    if (!connected()) throw new Error("Connect your printer first.");
    const bitmap = await createImageBitmap(blob), canvas = document.createElement("canvas");
    canvas.width = bitmap.width; canvas.height = bitmap.height;
    canvas.getContext("2d").drawImage(bitmap, 0, 0);
    const page = lib.ImageEncoder.encodeCanvas(canvas, lib.PageColorType.SingleColor, "left");
    const meta = client.getModelMetadata();
    const task = client.protocol.newPrintTask(client.getPrintTaskType() ?? "D110", {
      totalPages: copies, density: Math.min(density, meta.densityMax), labelType: lib.LabelType.WithGaps,
    });
    let timer;
    client.stopHeartbeat();
    try {
      await task.printInit();
      await task.printPage(page, copies);
      await Promise.race([task.waitForFinished(), new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("Printing stalled. Some copies may have printed.")), 45000 + 10000 * copies);
      })]);
    } finally {
      clearTimeout(timer);
      if (connected()) {
        await client.protocol.printEnd().catch(e => console.warn("printEnd failed", e));
        client.startHeartbeat();
        await client.fetchRfidInfo();
      }
      update();
    }
  }

  // --- relay ---------------------------------------------------------------
  function openSocket() {
    $("address").hidden = local;
    $("mcpUrl").value = `${location.origin}/mcp/${secret}`;
    if (socket) return;
    const ws = socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/pair`);
    ws.onopen = () => { last = ""; ws.send(JSON.stringify({secret, token: localStorage.getItem("token"), state: state()})); };
    ws.onmessage = async event => {
      const msg = JSON.parse(event.data);
      if (msg.type === "ready") { retry = 1000; note("Ready for Claude."); update(); }
      if (msg.type !== "print") return;
      note("Printing…");
      let error = null;
      try {
        const png = Uint8Array.from(atob(msg.png), c => c.charCodeAt(0));
        await print(new Blob([png], {type: "image/png"}), msg.copies, msg.density);
        note(`Printed ${msg.copies} at ${new Date().toLocaleTimeString()}.`);
      } catch (e) { error = e.message || "Print failed"; note(error); }
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({type: "result", id: msg.id, error}));
    };
    ws.onclose = event => {
      if (socket !== ws) return;
      socket = null;
      if (event.code === 4001) return note("Claude is now using another tab. Reload this page to switch back.");
      note("Reconnecting to the server…");
      setTimeout(() => { if (!socket) openSocket(); }, retry);
      retry = Math.min(retry * 2, 30000);
    };
  }

  $("connect").onclick = async () => { await toggle(); };
  $("copyUrl").onclick = async () => note(await copy($("mcpUrl")));
  $("newUrl").onclick = () => {
    secret = newSecret();
    const old = socket; socket = null; old?.close();
    openSocket();
    note("New address created. The old one no longer works.");
  };
  document.addEventListener("visibilitychange", () => { if (!document.hidden && connected()) keepAwake(); });
  if (navigator.bluetooth) load().catch(e => note(e.message));
  else { $("connect").hidden = true; $("unsupported").hidden = false; }
  if (local) {
    $("pairHint").hidden = !navigator.bluetooth;
    $("unsupported").textContent = "To connect a printer, open http://localhost:8080 in Chrome or Edge on the computer running niimbot-bridge.";
  } else $("state").textContent = "No printer connected";

  return {print, connected, settingsChanged: () => { if (client && (!local || connected())) update(); }};
}
