# Connect Claude

There are three ways, from most private to least:

| App | How it runs | Needs Tailscale Funnel? |
|---|---|---|
| [Claude Desktop](#claude-desktop) | On your computer, started by Claude Desktop | No |
| [Claude Code](#claude-code) | On your computer, or on your homelab over your tailnet | No |
| [claude.ai](#claudeai-on-the-web-and-phone) | On your homelab, called from Anthropic's servers | Yes |

Do the [setup](setup.md) first, on the machine where the connector will run.

## Claude Desktop

Claude Desktop starts the connector itself on your computer, so nothing is opened to the internet. Your computer needs
Tailscale running so the connector can reach Immich, and the photos you post must be in the source folder on this
computer.

1. In Claude Desktop, open **Settings** from the Claude menu in your computer's menu bar (not the settings inside the
   chat window), go to **Developer** and click **Edit Config**. That opens `claude_desktop_config.json`:
   - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
   - Windows: `%APPDATA%\Claude\claude_desktop_config.json`
2. Add the connector under `mcpServers` (keep any servers already there). This reads your settings file, so the
   values live in one place:

   ```json
   {
     "mcpServers": {
       "ready-to-post": {
         "command": "/bin/sh",
         "args": ["-c", "set -a; . \"$HOME/.config/ready-to-post/env\"; exec \"$HOME/.local/bin/ready-to-post-mcp\""]
       }
     }
   }
   ```

   If you would rather not use a settings file, or you are on Windows, set the values directly:

   ```json
   {
     "mcpServers": {
       "ready-to-post": {
         "command": "/Users/<you>/.local/bin/ready-to-post-mcp",
         "env": {
           "IMMICH_URL": "http://<immich-machine>.<your-tailnet>.ts.net:2283/api",
           "IMMICH_KEY_FILE": "/Users/<you>/.config/ready-to-post/immich.key",
           "READY_TO_POST_SOURCE": "/Users/<you>/Pictures/to-post",
           "READY_TO_POST_OUTBOX": "/Users/<you>/.local/share/ready-to-post/outbox",
           "READY_TO_POST_STATE": "/Users/<you>/.local/share/ready-to-post/state",
           "TELEGRAM_BOT_TOKEN_FILE": "/Users/<you>/.config/ready-to-post/telegram.token",
           "TELEGRAM_CHAT_ID": "<your chat id>"
         }
       }
     }
   }
   ```

3. Quit Claude Desktop completely and open it again.
4. In a new chat, click the **+** button in the message box, then **Connectors**. You should see **ready-to-post**
   with three tools: `list_post_images`, `prepare_post` and `ready_to_post`.
5. Try it: "What photos do I have to post?" Claude asks before each tool call. Approve `list_post_images`.

**If it doesn't show up:** check the JSON is valid, that every path is a full path, and read the logs in
`~/Library/Logs/Claude/` (`mcp-server-ready-to-post.log` has the connector's own messages). Running the `command`
from the config in a terminal should start and wait silently; press Ctrl+C to stop it.

## Claude Code

### On your computer (stdio)

```sh
claude mcp add --scope user --transport stdio ready-to-post \
  -- /bin/sh -c 'set -a; . "$HOME/.config/ready-to-post/env"; exec "$HOME/.local/bin/ready-to-post-mcp"'
claude mcp list          # ready-to-post should say Connected
```

`--scope user` makes it available in every project. Inside a session, `/mcp` shows its status and tools.

### From your homelab, over your tailnet only

Use this when the photos live on your homelab and you want to use them from any computer in your tailnet, without
opening anything to the internet. On the homelab, follow steps 1 to 3 of
[running it on your homelab](tailscale.md#run-it-on-your-homelab), then share it inside your tailnet:

```sh
sudo tailscale serve --bg --https=443 http://127.0.0.1:8765
```

On your computer:

```sh
claude mcp add --scope user --transport http ready-to-post \
  "https://<homelab>.<your-tailnet>.ts.net/mcp/<your secret>"
```

## claude.ai (on the web and phone)

claude.ai calls connectors from Anthropic's servers, not from your computer, so the connector must be reachable from
the internet. That means [Tailscale Funnel](tailscale.md#open-it-to-the-internet-with-funnel). Read the
[security notes](../README.md#security-what-you-are-exposing) first.

1. On your homelab, [run the connector and turn on Funnel](tailscale.md). Note your URL:
   `https://<homelab>.<your-tailnet>.ts.net/mcp/<your secret>`.
2. In claude.ai, go to **Customize**, then **Connectors**, and click **Add custom connector**. (On a Team or
   Enterprise plan, an Owner adds it under **Organization settings**, **Connectors**.)
3. Give it a name, such as Ready to Post, and paste the URL.
4. If it asks how people sign in, choose **No sign-in**. Leave OAuth settings empty. The secret in the URL is what
   keeps strangers out.
5. Click **Add**.
6. In a chat, click **+**, then **Connectors**, and turn **Ready to Post** on.
7. When Claude asks to use `ready_to_post`, approve that one call rather than clicking **Always allow**, so you see
   each upload before it happens. Under **Customize**, **Connectors** you can also block any tool you don't want.

Free plans can add one custom connector. To stop, remove the connector in claude.ai and
[turn Funnel off](tailscale.md#turn-it-off).
