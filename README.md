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

Tried one? Please open an issue and say how it went. Browser mode has only been tested with a simulated printer.

## Quick start

For Linux, such as a PC or Raspberry Pi (64-bit), with Bluetooth and Docker. On a Mac or Windows, use
[browser mode](#browser-mode).

```sh
mkdir niimbot-bridge && cd niimbot-bridge
curl -O https://raw.githubusercontent.com/m4ary/niimbot-bridge/main/compose.yaml
docker compose up -d
```

Turn the printer on, close the NIIMBOT phone app, and open `http://<host>:8080`. Under **Printer**, scan and pick yours.

## Connect Claude

**Claude Code:** copy the command from the page.

**Claude website and phone app:** run this, reload the page, and add the secret link to Claude as a custom connector.

```sh
docker compose --profile remote up -d
```

Anyone with the link can print, but nothing else is reachable from the internet. It uses a free Cloudflare tunnel, and
the link changes when the tunnel restarts. To turn it off, run `docker compose --profile remote stop tunnel`.

## Settings

Anyone on your network can print unless you set `TOKEN`. Settings go in a `.env` file next to `compose.yaml`.

| Variable | Default | |
|---|---|---|
| `TOKEN` | none | Password for the web page and Claude Code |
| `LABEL_LOOKUP` | `true` | Send the roll's barcode to NIIMBOT to get its name and size |

To update, run `docker compose pull`, then the same `up` command again.

## Browser mode

Chrome or Edge connects to the printer instead of the server, so keep the tab open. The page gives you a private MCP
address for Claude.

**On your own Mac or Windows PC:** run this and open `http://localhost:8080`. Works with Claude Code only.

```sh
docker run -d --name niimbot-bridge -p 127.0.0.1:8080:8080 -e PUBLIC=true ghcr.io/m4ary/niimbot-bridge
```

**On a public website, where visitors use their own printers:** you need a domain name, and ports 80 and 443 open.

```sh
curl -O https://raw.githubusercontent.com/m4ary/niimbot-bridge/main/compose.public.yaml
DOMAIN=labels.example.com docker compose -f compose.public.yaml up -d
```

<div align="center">

## Credits

[hass-niimbot](https://github.com/eigger/hass-niimbot) · [niimbluelib](https://github.com/MultiMote/niimbluelib) · [Noto Emoji](https://github.com/google/fonts/tree/main/ofl/notoemoji)

[MIT](LICENSE) · Unofficial, not affiliated with NIIMBOT

</div>
