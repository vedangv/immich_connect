# Set up the connector (all apps)

Do this once on the machine that will run the connector. For Claude Desktop and Claude Code that is your own computer.
For ChatGPT and claude.ai it is usually your homelab server, the machine that will stay on and be reachable through
Tailscale.

## 1. Install it

You need Python 3.11 or newer and [pipx](https://pipx.pypa.io).

```sh
pipx install "immich-ready-to-post[mcp,images] @ git+https://github.com/vedangv/immich_connect"
ready-to-post-mcp --help
```

`mcp` adds the MCP server, and `images` adds Pillow so `prepare_post` can turn photos upright and resize them. Note
the full path that `which ready-to-post-mcp` prints (usually `~/.local/bin/ready-to-post-mcp`): some apps need it.

## 2. Make an Immich API key that can do almost nothing

In Immich, open **Account Settings**, then **API Keys**, and create a key with only these permissions:

`asset.upload`, `album.read`, `album.create`, `albumAsset.create`

Save it in a file only you can read:

```sh
mkdir -p ~/.config/ready-to-post
install -m 600 /dev/null ~/.config/ready-to-post/immich.key
nano ~/.config/ready-to-post/immich.key        # paste the key, save
```

## 3. Make a Telegram bot (optional)

Skip this if you only want posts filed in Immich.

1. In Telegram, message [@BotFather](https://t.me/BotFather), send `/newbot` and follow the prompts. It gives you a token.
2. Save the token the same way:

   ```sh
   install -m 600 /dev/null ~/.config/ready-to-post/telegram.token
   nano ~/.config/ready-to-post/telegram.token  # paste the token, save
   ```

3. Send your new bot any message, such as "hi", so it is allowed to write to you.
4. Find your chat id. This prints it without putting the token in your shell history:

   ```sh
   curl -s "https://api.telegram.org/bot$(cat ~/.config/ready-to-post/telegram.token)/getUpdates" \
     | python3 -c 'import json,sys; print({u["message"]["chat"]["id"] for u in json.load(sys.stdin)["result"] if "message" in u})'
   ```

The bot only ever writes to that one chat id.

## 4. Make the folders

```sh
mkdir -p ~/.local/share/ready-to-post/outbox ~/.local/share/ready-to-post/state
mkdir -p ~/Pictures/to-post                    # put JPEGs you want to post here
```

The source folder is the only place the connector reads photos from. It never changes or deletes them; it copies them
into the outbox.

## 5. Write the settings file

```sh
install -m 600 /dev/null ~/.config/ready-to-post/env
```

Then put this in `~/.config/ready-to-post/env`, with your own values (an annotated copy is in
[`contrib/ready-to-post.env.example`](../contrib/ready-to-post.env.example)):

```sh
IMMICH_URL=http://<immich-machine>.<your-tailnet>.ts.net:2283/api
IMMICH_KEY_FILE=/home/<you>/.config/ready-to-post/immich.key
READY_TO_POST_SOURCE=/home/<you>/Pictures/to-post
READY_TO_POST_OUTBOX=/home/<you>/.local/share/ready-to-post/outbox
READY_TO_POST_STATE=/home/<you>/.local/share/ready-to-post/state
TELEGRAM_BOT_TOKEN_FILE=/home/<you>/.config/ready-to-post/telegram.token
TELEGRAM_CHAT_ID=<your chat id>
```

Use full paths, not `~`, because some apps start the connector without a shell. Avoid spaces in paths, or put the
value in double quotes. For `IMMICH_URL`:

- On the machine that runs Immich, use `http://127.0.0.1:2283/api`.
- On another machine in your tailnet, use the Immich machine's MagicDNS name, as above. Traffic between tailnet
  machines is encrypted by Tailscale, so `http://` is fine there.
- The URL must end in `/api`.

## 6. Check it

```sh
set -a; . ~/.config/ready-to-post/env; set +a
ready-to-post-mcp --check
```

The check asks Immich for the album by name and asks Telegram for the bot's name. It uploads and sends nothing, and it
never prints a key or token. Fix anything marked `FAIL` before you connect an app. Add `--http` to also check the
settings for ChatGPT and claude.ai.

Next: [connect Claude](claude.md) or [connect ChatGPT](chatgpt.md), then follow the [test plan](testing.md).
