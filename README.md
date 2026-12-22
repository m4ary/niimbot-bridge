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

## Quick start

**Linux**, such as a PC or Raspberry Pi (64-bit), with Bluetooth and Docker:

```sh
mkdir niimbot-bridge && cd niimbot-bridge
curl -O https://raw.githubusercontent.com/m4ary/niimbot-bridge/main/compose.yaml
docker compose up -d
```

Turn the printer on, close the NIIMBOT phone app, and open `http://<host>:8080`. Under **Printer**, scan and pick yours.

Anyone on your network can print. Set `TOKEN` to require a password.

**Mac or Windows**, with Docker and Chrome or Edge:

```sh
docker run -d --name niimbot-bridge -p 127.0.0.1:8080:8080 -e PUBLIC=true ghcr.io/m4ary/niimbot-bridge
```

Open `http://localhost:8080` and click **Connect printer**. The browser makes the Bluetooth connection, so keep the tab
open. For Claude Code, use the MCP address shown on the page.

## Connect Claude

On Linux. **Claude Code**, on your network:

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
curl -O https://raw.githubusercontent.com/m4ary/niimbot-bridge/main/compose.public.yaml
DOMAIN=labels.example.com docker compose -f compose.public.yaml up -d
```

Visitors must keep the tab open while printing. Labels pass through the server but are not stored.

## Update

```sh
docker compose pull
docker compose up -d
```

Using the secret link? Add `--profile remote` after `docker compose`. In public mode, add `-f compose.public.yaml` and set `DOMAIN` as before.

<div align="center">

## Credits

[hass-niimbot](https://github.com/eigger/hass-niimbot) · [niimbluelib](https://github.com/MultiMote/niimbluelib) · [Noto Emoji](https://github.com/google/fonts/tree/main/ofl/notoemoji)

[MIT](LICENSE) · Unofficial, not affiliated with NIIMBOT

</div>
