# Ready to Post for Immich

Get Instagram posts ready with your AI agent, without handing it your photo library.

You pick the photos and write the caption with your agent. This connector copies the images into a clean post
package, files them in an [Immich](https://immich.app) album called **Ready to Post**, and sends the images, caption,
hashtags and alt text to you on Telegram, so you can post from your phone by hand.

It works with:

- **Hermes Agent**, as a plugin (`ready_to_post/`).
- **Claude** (Claude Desktop, Claude Code, claude.ai), **ChatGPT**, and any other MCP client, as an MCP server
  (`ready-to-post-mcp`).

What it will never do: post to Instagram, read or download anything from Immich, delete anything, or change your
original photos. Its Immich key can only upload, create an album and add to it. Running it twice never uploads,
files or sends anything twice.

Built and tested against Hermes Agent v0.23.4, Immich v3.4.2 and the MCP Python SDK 2.x. Python 3.11+.

## Tools

| Tool | What it does | Changes anything? |
|---|---|---|
| `list_post_images` | Lists the folders and JPEGs in your source folder, newest first. | No |
| `prepare_post` | Copies the chosen JPEGs into a new package in the outbox, in order, with the caption and alt text. Removes camera and GPS metadata. With Pillow installed, turns images upright and scales them to 1080 px wide. | Writes a folder in the outbox only |
| `ready_to_post` | Checks a package, uploads its images to Immich (skipping any it already has), adds them to the album in order, then sends them to you on Telegram. | Uploads to Immich, messages you |

The intended flow: the agent lists images, prepares a package, shows it to you, and calls `ready_to_post` only when
you say so. The included skill (for Hermes) and the server instructions (for MCP clients) tell the agent this.
ChatGPT also asks you to confirm before it calls a tool that is not marked read-only.

`ready_to_post` returns JSON with `status` = `complete | partial | refused | dry_run | error`, the Immich asset id of
each image, and the album and Telegram outcome. A retry after `partial` picks up where it stopped.

## Before you start: an Immich key that can do almost nothing

In Immich (Account Settings, API Keys) create a key with exactly these four permissions:

`asset.upload`, `album.read`, `album.create`, `albumAsset.create`

Nothing else: not `asset.read`, `asset.download`, `asset.delete`, `album.update`, `album.delete` or `all`.
`album.read` shows album names, not photos.

Save it in a file that only the user running the connector can read:

```sh
mkdir -p ~/.config/ready-to-post
install -m 600 /dev/null ~/.config/ready-to-post/immich.key
# then paste the key into that file
```

The connector refuses a key file that is a symlink, belongs to another user, or is readable by anyone else.

## Getting posts to Telegram

Pick one `delivery` mode:

| Mode | How it sends | Use it with |
|---|---|---|
| `hermes_send` | Hermes's own `hermes send`, with the bot Hermes already has. The connector never sees the token. | Hermes |
| `telegram_bot` | The Telegram Bot API, with a token from a mode-600 file, to one chat id. | MCP server |
| `reply` | Sends nothing; returns the text and `MEDIA:` lines for the agent to say. | Hermes |
| `none` | Sends nothing; the post is only filed in Immich. | Anything |

For `telegram_bot`: create a bot with [@BotFather](https://t.me/BotFather), send it any message, and find your chat id
with `https://api.telegram.org/bot<token>/getUpdates`. Save the token like the Immich key:

```sh
install -m 600 /dev/null ~/.config/ready-to-post/telegram.token   # then paste the token in
```

The bot only ever writes to that one chat id. The token is never written to a log or a tool result.

## Use with Hermes Agent

1. Copy or symlink the `ready_to_post/` folder to `~/.hermes/plugins/ready_to_post/`.
2. Merge [`config.example.yaml`](config.example.yaml) into `~/.hermes/config.yaml` and fill in the paths.
3. If `hermes send` has a strict media policy, add `HERMES_MEDIA_ALLOW_DIRS=/path/to/outbox` to Hermes's environment.
4. Check it: `hermes plugins doctor ~/.hermes/plugins/ready_to_post --ci`, then ask Hermes to call `ready_to_post`
   with `dry_run: true` on a package. A dry run touches neither Immich nor Telegram.

If you use a tool-approval guard with Hermes, treat `ready_to_post` as high-stakes: it uploads and messages you.

| Setting | Default | What it does |
|---|---|---|
| `immich_url` | (required) | Your Immich API base, `http(s)://host[:port]/api`. |
| `immich_key_file` | (required) | Path to the mode-600 key file. The key itself is never a setting. |
| `outbox_dir` | (required) | Where packages are written and read. |
| `state_dir` | (required) | Where the connector remembers what it already sent. |
| `source_dir` | (empty) | The folder `list_post_images` and `prepare_post` may read. Without it they are off. |
| `album_name` | `Ready to Post` | The Immich album. |
| `delivery` | `hermes_send` | See the table above. |
| `telegram_target` | `telegram` | Where `hermes send` delivers: `telegram` or `telegram:<chat>`. |
| `telegram_bot_token_file`, `telegram_chat_id` | (empty) | For `delivery: telegram_bot`. |
| `as_document` | `false` | Send images as files, so Telegram does not recompress them. |
| `max_edge` | `2160` | Refuse any image with a longer edge, so originals never leave. |
| `resize_to` | `1080` | With Pillow, scale prepared images to this width. `0` turns it off. |
| `approval_check` | `"off"` | `"required"` makes `ready_to_post` ask an approval hook first and refuse without one. Quote it: YAML reads a bare off as false. |
| `approval_mcp_server`, `approval_mcp_tool` | (empty) | An MCP tool Hermes knows that approves a post. Setting both turns `approval_check` on. |
| `hermes_bin` | `hermes` | Path to the `hermes` CLI. |

**Approval hook (optional).** If another app of yours decides which posts are approved, point
`approval_mcp_server` and `approval_mcp_tool` at it and add that server to the plugin's `mcp_allowlist`. The tool gets
`{"post_id": ..., "revision": ...}` and must answer `{"approved": true}`, or `{"approved": false, "reason": "..."}`.
Any other answer, or no answer, refuses the post.

## Use with Claude and ChatGPT (MCP server)

Step-by-step guides:

1. **[Set up the connector](docs/setup.md):** install it, make the Immich key and Telegram bot, and run
   `ready-to-post-mcp --check`.
2. **[Connect Claude](docs/claude.md):** Claude Desktop, Claude Code, or claude.ai.
3. **[Connect ChatGPT](docs/chatgpt.md):** through Tailscale Funnel.
4. **[Test it](docs/testing.md):** a checklist with a throwaway photo, before you rely on it.

[Reach the connector with Tailscale](docs/tailscale.md) covers running it on a homelab, Serve and Funnel.

### How each app reaches it

Claude Desktop and Claude Code run on your computer, so they start the connector themselves and nothing is opened to
the internet. ChatGPT and claude.ai call connectors from their own servers, so they need an HTTPS address they can
reach. [Tailscale](https://tailscale.com) covers both cases.

| App | How it connects | Who can reach the connector |
|---|---|---|
| Claude Desktop | Started by the app on your computer | Only your computer |
| Claude Code | Started on your computer, or HTTP over `tailscale serve` | Your computer, or your tailnet |
| ChatGPT | HTTPS through `tailscale funnel` | Anyone with the full URL |
| claude.ai | HTTPS through `tailscale funnel` | Anyone with the full URL |

Your Immich server is never exposed in any of these. Only the connector's endpoint is.

### Settings

The MCP server reads environment variables, usually from `~/.config/ready-to-post/env`
([example](contrib/ready-to-post.env.example)):

| Variable | What it does |
|---|---|
| `IMMICH_URL`, `IMMICH_KEY_FILE` | Your Immich API address (ending in `/api`) and the path of the key file |
| `READY_TO_POST_SOURCE` | The folder photos are read from. Without it, `list_post_images` and `prepare_post` are off |
| `READY_TO_POST_OUTBOX`, `READY_TO_POST_STATE` | Where packages are written, and where the connector remembers what it sent |
| `TELEGRAM_BOT_TOKEN_FILE`, `TELEGRAM_CHAT_ID` | Telegram delivery. With a token file set, `delivery` defaults to `telegram_bot`, otherwise `none` |
| `READY_TO_POST_DELIVERY`, `READY_TO_POST_ALBUM`, `READY_TO_POST_AS_DOCUMENT`, `READY_TO_POST_MAX_EDGE`, `READY_TO_POST_RESIZE_TO` | Same as the Hermes settings of the same name |
| `READY_TO_POST_HTTP_SECRET`, `READY_TO_POST_ALLOWED_HOSTS` | HTTP mode only: the secret in the URL, and your machine's `.ts.net` name |

Commands:

```sh
ready-to-post-mcp                     # for Claude Desktop and Claude Code (stdio)
ready-to-post-mcp --http              # HTTP on 127.0.0.1:8765, at /mcp/<secret>
ready-to-post-mcp --check [--http]    # check the setup; uploads and sends nothing
```

## Security: what you are exposing

- **Immich itself stays private.** Nothing here opens Immich to the internet. The connector talks to Immich over
  localhost or your tailnet, with a key that cannot read, download or delete anything.
- **With Funnel, the MCP endpoint is public to anyone who has the full URL.** The secret path is the only lock, since
  ChatGPT cannot send an API key. Treat the URL as a password: do not paste it in chats or screenshots, and change the
  secret if it leaks. The server never writes the path to its logs, and it refuses requests for any other host name.
- **What someone with the URL could do:** see the file names in your source folder, make packages in your outbox,
  upload those images to your Immich "Ready to Post" album, and send them to your own Telegram chat. They could not
  read your library, see other albums' photos, delete anything, post to Instagram, or message anyone but you. They
  never get the Immich key or the bot token.
- **Your machine's name becomes public.** Funnel publishes `<machine>.<your-tailnet>.ts.net` in public DNS and in
  certificate transparency logs. Name the machine accordingly. Tailscale's relays do not decrypt the traffic and your
  home IP is not revealed.
- **Funnel is beta and rate-limited.** It is fine for a handful of photos, not for bulk transfers.
- **Prefer the private options.** Claude Desktop and Claude Code need no Funnel at all. Turn Funnel on only while you
  use ChatGPT or claude.ai, or put an OAuth proxy in front of the server instead of the secret path.
- **Approve uploads one at a time.** The skill and server instructions ask the agent to show you the package
  before calling `ready_to_post`. If your agent app lets you require confirmation for a tool, require it for
  `ready_to_post`.

## Package format

`prepare_post` writes packages for you, but any tool can write one. A package is a folder
`<outbox>/<post_id>-r<revision>/` that holds exactly these regular files (no symlinks, extras or hidden files):

```
01.jpg ... NN.jpg    up to 20 images, named in posting order
caption.txt          the caption, followed by one newline
alt-text.txt         one line per image: "01.jpg: <alt text>"
package.json
```

```json
{
  "schema": "ready-to-post/1",
  "post_id": "ridge-sunset",
  "revision": 1,
  "published": false,
  "caption": "Golden hour on the ridge #landscape #film",
  "images": [
    {"position": 1, "name": "01.jpg", "sha256": "<64 hex>", "bytes": 123456,
     "width": 1080, "height": 1350, "alt_text": "A ridge at sunset"}
  ]
}
```

Every image must match its recorded SHA-256, byte size and pixel size, be a JPEG with no EXIF or XMP metadata, and
have no edge longer than `max_edge`. `caption.txt` and `alt-text.txt` must match the record. If the tool call passes
`post_id` or `revision`, they must match too. Hashtags are read from the caption.

## Tests

Before relying on it, follow the [test plan](docs/testing.md). The automated tests fake Immich, Telegram and
`hermes send`; nothing touches the network.

```sh
python -m pip install -e ".[dev,mcp]"
python -m pytest -q
# optional: also run the real Hermes plugin discovery test (Python 3.14+ and Hermes's dependencies)
HERMES_SRC=/path/to/hermes-agent python -m pytest -q
```

Without the MCP SDK the MCP server tests are skipped and the rest still run.

## License

MIT. See [LICENSE](LICENSE).
