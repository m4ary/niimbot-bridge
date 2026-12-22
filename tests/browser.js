// Printing through a browser tab, end to end, in public mode or on a server without Bluetooth: the real page and niimbluelib in Chromium, with a simulated Bluetooth D110.
// Usage: node browser.js http://localhost:8080   (Web Bluetooth needs HTTPS or localhost)
const { chromium } = require("playwright");
const assert = require("assert");
const base = process.argv[2];

function fakePrinter() {
  const hex = s => Uint8Array.from(s.match(/../g).map(b => parseInt(b, 16)));
  const INFO = {8: "0900", 9: "0522", 10: "03", 11: "47333236303330333036", 12: "051e", 7: "04", 3: "01"};
  const ACK = {0x21: 0x31, 0x23: 0x33, 0x01: 0x02, 0x20: 0x30, 0x03: 0x04, 0x13: 0x14, 0x15: 0x16, 0xe3: 0xe4, 0xf3: 0xf4};
  const char = new EventTarget(), device = new EventTarget();
  let page, quantity = 1, polls = 0;
  window.pages = [];
  function reply(kind, data) {
    const body = [kind, data.length, ...data], bytes = [0x55, 0x55, ...body, body.reduce((a, b) => a ^ b), 0xaa, 0xaa];
    char.value = new DataView(Uint8Array.from(bytes).buffer);
    setTimeout(() => char.dispatchEvent(new Event("characteristicvaluechanged")));
  }
  char.uuid = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f";
  char.properties = {notify: true, writeWithoutResponse: true};
  char.startNotifications = async () => char;
  char.writeValueWithoutResponse = async buffer => {
    let p = new Uint8Array(buffer); if (p[0] === 3) p = p.slice(1);
    const cmd = p[2], d = p.slice(4, 4 + p[3]), u16 = i => d[i] << 8 | d[i + 1];
    if (cmd === 0xc1) reply(0xc2, [1]);
    else if (cmd === 0x40 && INFO[d[0]]) reply(0x40 + d[0], hex(INFO[d[0]]));
    else if (cmd === 0xdc && d[0] === 1) reply(0xdd, hex("0fd700640064324d0103"));
    else if (cmd === 0x1a) reply(0x1b, hex("881dab43d38c000008303232383232383010505a314733313133333030303033383500fc004d01"));
    else if (cmd === 0xa3) reply(0xb3, ++polls < 2 ? [0, 0, 50, 0] : [quantity >> 8, quantity & 255, 100, 100]);
    else if (cmd === 0x85 || cmd === 0x83) {
      const dots = [];
      if (cmd === 0x85) for (let i = 0; i < (d.length - 6) * 8; i++) { if (d[6 + (i >> 3)] & 0x80 >> i % 8) dots.push(i); }
      else for (let i = 6; i < d.length; i += 2) dots.push(u16(i));
      for (let y = u16(0); y < u16(0) + d[5]; y++) for (const x of dots) page.black.push(`${x},${y}`);
    } else if (cmd === 0x84) { /* empty rows */ }
    else if (ACK[cmd]) {
      if (cmd === 0x13) { page = {rows: u16(0), cols: u16(2), black: []}; polls = 0; }
      if (cmd === 0x15) quantity = u16(0);
      if (cmd === 0xe3) window.pages.push({...page, quantity});
      reply(ACK[cmd], [1]);
    } else reply(0, [1]);
  };
  device.name = "D110-TEST";
  device.gatt = {
    connect: async () => device.gatt,
    disconnect: () => device.dispatchEvent(new Event("gattserverdisconnected")),
    getPrimaryServices: async () => [{uuid: "e7810a71-73ae-499d-8c15-faa9aef0c3f2", getCharacteristics: async () => [char]}],
  };
  Object.defineProperty(navigator, "bluetooth", {value: {requestDevice: async () => device}});
}

async function tool(url, name, args) {
  const res = await fetch(url, {method: "POST", headers: {"content-type": "application/json", accept: "application/json, text/event-stream"},
    body: JSON.stringify({jsonrpc: "2.0", id: 1, method: "tools/call", params: {name, arguments: args}})});
  return (await res.json()).result;
}

(async () => {
  const browser = await chromium.launch(), errors = [];
  const page = await browser.newPage({viewport: {width: 760, height: 900}, deviceScaleFactor: 2});
  page.on("pageerror", e => errors.push(e.message));
  page.on("console", m => /Content Security|Refused/.test(m.text()) && errors.push(m.text()));
  await page.addInitScript(fakePrinter);
  await page.goto(base);
  await page.click("#connect");
  await page.waitForFunction(() => document.querySelector("#pairMessage").textContent === "Ready for Claude.", null, {timeout: 15000});
  if (!(await (await fetch(base + "/config")).json()).public) return local(page);
  const url = await page.inputValue("#mcpUrl");

  const status = JSON.parse((await tool(url, "printer_status", {})).content[0].text);
  assert.deepEqual([status.connected, status.printer, status.model, status.battery_percent, status.labels_remaining],
    [true, "D110-TEST", "D110", 75, 175]);

  // From MCP: the dots the printer received equal the server's image, turned clockwise
  const label = {width_mm: 40, height_mm: 12, text: "Spare fuses\n10 A", qr: "https://example.com/a/1"};
  const printed = await tool(url, "print_label", {...label, copies: 3});
  assert(!printed.isError, printed.content[0].text);
  const differences = await page.evaluate(async label => {
    const res = await fetch("/api/preview", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(label)});
    const bmp = await createImageBitmap(await res.blob()), c = new OffscreenCanvas(bmp.width, bmp.height), g = c.getContext("2d");
    g.drawImage(bmp, 0, 0);
    const px = g.getImageData(0, 0, c.width, c.height).data, got = window.pages.at(-1), want = new Set();
    for (let y = 0; y < c.height; y++) for (let x = 0; x < c.width; x++) if (px[(y * c.width + x) * 4] < 128) want.add(`${c.height - 1 - y},${x}`);
    const have = new Set(got.black);
    return {rows: got.rows, cols: got.cols, quantity: got.quantity, dots: want.size, wrong: [...want].filter(d => !have.has(d)).length + [...have].filter(d => !want.has(d)).length};
  }, label);
  assert.deepEqual({...differences, dots: differences.dots > 500}, {rows: 320, cols: 96, quantity: 3, dots: true, wrong: 0});

  // The roll was identified and its size taken over (needs internet access to NIIMBOT's catalogue)
  if (status.label_name) assert.equal(await page.inputValue("#size"), "30x15");
  await page.selectOption("#size", "40x12");

  // From the page itself
  await page.fill("#text", "Hello"); await page.waitForSelector("#print:not([disabled])");
  await page.click("#print");
  await page.waitForFunction(() => document.querySelector("#message").textContent === "Printed 1 label.");
  assert.equal(await page.evaluate(() => window.pages.length), 2);
  if (process.argv[3]) await page.screenshot({path: process.argv[3], fullPage: true});

  // A new address retires the old one; a disconnected printer is explained
  await page.click("#newUrl"); await page.waitForTimeout(500);
  const next = await page.inputValue("#mcpUrl");
  assert.notEqual(next, url);
  assert.match((await tool(url, "print_label", {text: "x"})).content[0].text, /No printer is paired/);
  await page.click("#connect"); await page.waitForTimeout(300);
  assert.match((await tool(next, "print_label", {text: "x"})).content[0].text, /not connected/);
  assert.equal(await page.evaluate(() => window.pages.length), 2);

  const plain = await browser.newPage({viewport: {width: 360, height: 740}});
  await plain.addInitScript(() => Object.defineProperty(navigator, "bluetooth", {value: undefined}));
  await plain.goto(base); await plain.waitForSelector("#unsupported:not([hidden])");
  assert(!await plain.evaluate(() => document.documentElement.scrollWidth > innerWidth));
  assert.deepEqual(errors, []);
  console.log("browser test passed");
  await browser.close();

  // One command on a Mac: the tab is the printer for Claude's normal address and for other devices
  async function local(page) {
    const url = await page.inputValue("#privateUrl"), count = () => page.evaluate(() => window.pages.length);
    assert.equal(url, new URL(base).origin + "/mcp");
    assert(await page.isHidden("#address") && await page.isHidden("#printerPanel"));
    assert.equal(JSON.parse((await tool(url, "printer_status", {})).content[0].text).printer, "D110-TEST");
    const res = await tool(url, "print_label", {text: "Hi"});
    assert(!res.isError, res.content[0].text); assert.equal(await count(), 1);
    await page.fill("#text", "Hello"); await page.waitForSelector("#print:not([disabled])"); await page.click("#print");
    await page.waitForFunction(() => document.querySelector("#message").textContent === "Printed 1 label.");
    assert.equal(await count(), 2);
    const phone = await browser.newPage({viewport: {width: 360, height: 740}});
    await phone.addInitScript(() => Object.defineProperty(navigator, "bluetooth", {value: undefined}));
    await phone.goto(base); await phone.waitForSelector("#unsupported:not([hidden])");
    await phone.waitForFunction(() => document.querySelector("#state").textContent.startsWith("Connected"));
    await phone.fill("#text", "Phone"); await phone.waitForSelector("#print:not([disabled])"); await phone.click("#print");
    await phone.waitForFunction(() => document.querySelector("#message").textContent.startsWith("Printed 1 label"));
    assert.equal(await count(), 3);
    if (process.argv[3]) await page.screenshot({path: process.argv[3], fullPage: true});
    await page.click("#connect"); await page.waitForTimeout(300);
    assert.match((await tool(url, "print_label", {text: "x"})).content[0].text, /not connected/);
    assert.deepEqual(errors, []);
    console.log("browser test passed (local)");
    await browser.close();
  }
})().catch(e => { console.error(e); process.exit(1); });
