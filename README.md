# niimbot-bridge

Print labels on a NIIMBOT D110 from a web page or from an AI assistant such as Claude, over
[MCP](https://modelcontextprotocol.io). One small, self-hosted container.

> Unofficial project, not affiliated with or endorsed by NIIMBOT.

<img src="docs/screenshot.png" width="520" alt="Web page with a label preview showing the text Spare fuses and a lightning emoji, and the printing options below it">

- **Labels:** text that sizes itself to fit, emoji, QR codes and images, with a preview of the exact dots that print. Drag the text to move it, or its corner to resize it.
- **Knows your labels:** detects the loaded roll and sets the label size.
- **MCP tools:** Claude can check the printer, show you a preview and print.
- **Your printer or everyone's:** use a Raspberry Pi's Bluetooth, or let each visitor pair their own printer in the browser.

## Choose a mode

| | Private (default) | Public (`PUBLIC=true`) |
|---|---|---|
| Who prints | You, on your own printer | Any visitor, on their own printer, without an account |
| Bluetooth link | The machine running the container | The visitor's browser tab |
| Runs on | A Raspberry Pi or Linux PC near the printer | Any server with a domain name |
| MCP address | `http://<host>:8080/mcp`, plus an optional secret `https://` link | `https://<domain>/mcp/<secret>`, one per visitor |

## Private mode

You need 64-bit Linux (such as Raspberry Pi OS on a Pi 3 or newer) with Bluetooth, and Docker with Compose.

```sh
git clone https://github.com/m4ary/niimbot-bridge.git
cd niimbot-bridge
docker compose up -d
```

1. Turn the printer on and close the NIIMBOT phone app. The printer accepts one connection at a time.
2. Open `http://<host>:8080` and choose **Printer > Check printer**. There is no need to pair it with the system first.
3. Connect Claude Code. The page shows this command under **Connect Claude**:

   ```sh
   claude mcp add --transport http niimbot http://<host>:8080/mcp
   ```

Optional settings go in a `.env` file next to `compose.yaml`:

| Variable | Default | |
|---|---|---|
| `PRINTER` | `D110` | Name prefix or Bluetooth address. A choice saved in the web page wins. `mock` simulates a printer. |
| `LABEL_LOOKUP` | `true` | Look up the name and size of the loaded roll. Sends only its product barcode to NIIMBOT's server. |
| `TOKEN` | none | Require this token for the web page and MCP. |

**Without `TOKEN`, anyone on your network can print.** With it, add
`--header "Authorization: Bearer <TOKEN>"` to the `claude mcp add` command. Put HTTPS in front before making
the server reachable from the internet.

### Use it from the Claude website or phone app

These need a public `https://` address. One command gives you one, with no account or domain:

```sh
docker compose --profile remote up -d
```

Reload the page, copy the link under **Claude website and phone app**, and add it to Claude as a custom connector.

- Anyone who has the link can print. **Get a new link** retires it.
- Only that link is reachable from the internet. The web page and the rest of the API stay on your network.
- It uses a free Cloudflare quick tunnel, so labels sent this way pass through Cloudflare. The address changes when
  the tunnel restarts; copy the new link into Claude when that happens.
- To turn it off: `docker compose --profile remote stop tunnel`

### Update

```sh
git pull
docker compose pull
docker compose up -d
```

If you use the `https://` link, add `--profile remote` after `docker compose` in the last two commands.

## Public mode

Point a domain name at the server and open ports 80 and 443. Caddy gets the HTTPS certificate, which browsers
require for Bluetooth.

```sh
DOMAIN=labels.example.com docker compose -f compose.public.yaml up -d
```

A visitor clicks **Connect printer**, picks their D110, and adds the private MCP address they are given to
Claude as a custom connector.

- **Browsers:** Chrome or Edge on a computer or Android. Safari, Firefox and iPhone browsers lack Web Bluetooth.
- **Keep the tab open** near the printer. After a reload the address stays the same, but the visitor has to click
  **Connect printer** again.
- **The address is the password.** Anyone who has it can print on that printer. **Get a new address** retires it.
- **Privacy:** labels pass through the server's memory and are not stored. The app does not log addresses.
- **Limits:** 10 MCP print jobs a minute per printer, 120 requests a minute per visitor, 1000 open tabs.
- **Run a single container.** Open tabs are tracked in its memory.

## MCP tools

| Tool | |
|---|---|
| `printer_status` | Battery, labels remaining, and the name and size of the loaded roll |
| `preview_label` | Returns the label as an image. Prints nothing. |
| `print_label` | Prints 1 to 50 copies |

Both label tools take `text`, `qr`, `image` (base64), `width_mm`, `height_mm`, `align`, `font_size`,
`text_x`, `text_y` (move the text, in mm) and `dither`.
Try asking: *"Make a label for the fuse box that says Spare fuses, 10 A. Show me first."*

## Troubleshooting

| Problem | Try |
|---|---|
| No printer found | Wake the printer, move it closer, and close the phone app |
| The scan lists the printer twice | If one entry fails, choose the other |
| Bluetooth is not reachable | Run `bluetoothctl power on` on the host, and check that its Bluetooth service is running |
| "These characters cannot be printed" | The built-in fonts cover Latin, Greek, Cyrillic, Arabic and emoji, but not Chinese, Japanese or Korean |
| Blank strip on 15 mm labels | Expected: the D110's print head is 12 mm wide |
| The phone app cannot connect | Wait a minute: the private-mode connection closes after 60 idle seconds |

## Credits

The Bluetooth work is done by two MIT-licensed projects, included here unmodified:

- [hass-niimbot](https://github.com/eigger/hass-niimbot) by eigger: the driver in `app/niimprint` (private mode)
- [niimbluelib](https://github.com/MultiMote/niimbluelib) by MultiMote: the library in `app/static/niimbluelib` (public mode)

Emoji are drawn with [Noto Emoji](https://github.com/google/fonts/tree/main/ofl/notoemoji) (SIL Open Font License).

For a full label designer, see [NiimBlue](https://github.com/MultiMote/niimblue). If you use Home Assistant,
hass-niimbot has its own MCP support.

## License

[MIT](LICENSE)
