<div align="center">

# niimbot-bridge

Print labels on a NIIMBOT printer from a web page or from Claude.

<img src="docs/screenshot.png" width="480" alt="Web page with a label preview showing the text Spare fuses and a lightning emoji, and the printing options below it">

Text, emoji, QR codes and images · Drag to move and resize · Detects your label roll · Works with [MCP](https://modelcontextprotocol.io)

</div>

## Tested printers

| Printer | Status |
|---|---|
| D110 | ✅ Tested |
| D11, D11S, B16, H1, H1S | Same print head, not tested yet |
| Wider models, such as B1 and B21 | Not supported |

Tried one? Please open an issue and say how it went. Public mode has only been tested with a simulated printer.

## Start

You need a Raspberry Pi 3 or newer (or any 64-bit Linux PC) with Bluetooth and Docker.

```sh
git clone https://github.com/m4ary/niimbot-bridge.git
cd niimbot-bridge
docker compose up -d
```

Turn the printer on, close the NIIMBOT phone app, and open `http://<host>:8080`. Under **Printer**, scan and pick yours.

Anyone on your network can print. Set `TOKEN` to require a password.

## Connect Claude

**Claude Code**, on your network:

```sh
claude mcp add --transport http niimbot http://<host>:8080/mcp
```

If you set `TOKEN`, add `--header "Authorization: Bearer <TOKEN>"`.

**Claude website and phone app:**

```sh
docker compose --profile remote up -d
```

Reload the page, copy the secret link, and add it to Claude as a custom connector.

- Anyone with the link can print. Nothing else is reachable from the internet.
- It uses a free Cloudflare tunnel. The link changes when the tunnel restarts.
- Turn it off with `docker compose --profile remote stop tunnel`.

Then ask: *"Make a label that says Spare fuses. Show me first."*

## Settings

Put these in a `.env` file next to `compose.yaml`.

| Variable | Default | |
|---|---|---|
| `TOKEN` | none | Password for the web page and local MCP |
| `LABEL_LOOKUP` | `true` | Send the roll's barcode to NIIMBOT to get its name and size |

## Public mode

Host it for everyone: visitors pair their own printer in Chrome or Edge, and each gets a private MCP link.
You need a server with a domain name and ports 80 and 443 open.

```sh
DOMAIN=labels.example.com docker compose -f compose.public.yaml up -d
```

Visitors must keep the tab open while printing. Labels pass through the server but are not stored.

## Update

```sh
git pull
docker compose pull
docker compose up -d
```

Using the secret link? Add `--profile remote` after `docker compose`. In public mode, add `-f compose.public.yaml` and set `DOMAIN` as before.

## Troubleshooting

| Problem | Try |
|---|---|
| No printer found | Wake it, move it closer, close the phone app |
| Printer listed twice | If one fails, choose the other |
| Bluetooth is not reachable | Run `bluetoothctl power on` on the host |
| Characters cannot be printed | Chinese, Japanese and Korean are not supported |
| Blank strip on 15 mm labels | Normal: the print head is 12 mm wide |

<div align="center">

## Credits

[hass-niimbot](https://github.com/eigger/hass-niimbot) · [niimbluelib](https://github.com/MultiMote/niimbluelib) · [Noto Emoji](https://github.com/google/fonts/tree/main/ofl/notoemoji)

[MIT](LICENSE) · Unofficial, not affiliated with NIIMBOT

</div>
