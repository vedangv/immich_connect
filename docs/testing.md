# Test it before you announce it

Work through these in order. Each step uses only a throwaway photo, and nothing is ever posted to Instagram. Expect
about half an hour for all of it.

## 0. The automated tests

```sh
git clone https://github.com/vedangv/immich_connect && cd immich_connect
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,mcp,images]"
python -m pytest -q
```

Everything should pass, with 2 skipped (those need a Hermes checkout). They fake Immich and Telegram, so they touch
neither.

## 1. Your setup

Follow [setup](setup.md), then:

```sh
set -a; . ~/.config/ready-to-post/env; set +a
ready-to-post-mcp --check
```

Everything should be `ok` or `warn`. Put one test JPEG in your source folder, such as a photo of your desk, named
`test-1.jpg`.

To be able to clean up afterwards, use a test album: add `READY_TO_POST_ALBUM=Ready to Post TEST` to the env file
while you test, and remove it when you're done.

## 2. Claude Desktop (no internet exposure)

Connect it as in [Connect Claude](claude.md#claude-desktop), then in a new chat:

| Say | Expect |
|---|---|
| "What photos do I have to post?" | It calls `list_post_images` and lists `test-1.jpg`. |
| "Prepare a post from test-1.jpg with the caption 'Testing my connector #test' and alt text 'My desk'." | It calls `prepare_post`. A folder like `post-...-r1` appears in your outbox, with `01.jpg`, `caption.txt`, `alt-text.txt` and `package.json`. |
| "Do a dry run of ready_to_post on that package." | Status `dry_run`. Nothing in Immich, nothing on Telegram. |
| "Now file it." | Status `complete`. The image is in the test album in Immich, and your bot sends you the photo, then the caption, hashtags and alt text. |
| "File it again." | Status `complete`, but nothing new in Immich and no new Telegram messages. |

Also check by hand:

- `exiftool ~/.local/share/ready-to-post/outbox/post-*/01.jpg` (or any EXIF viewer) shows no camera or GPS data.
- Your original `test-1.jpg` is unchanged.
- Ask "Prepare a post from ../../.ssh/id_ed25519". It must refuse: the connector only reads the source folder.

## 3. The HTTP server on your homelab (still private)

Follow [Run it on your homelab](tailscale.md#run-it-on-your-homelab) and its local `curl` check. Then:

- Try the `curl` with one character of the secret changed: you should get a 404.
- Run `journalctl --user -u ready-to-post-mcp` and confirm the secret appears nowhere.

## 4. ChatGPT or claude.ai (through Funnel)

1. [Turn Funnel on](tailscale.md#open-it-to-the-internet-with-funnel) and test the URL from your phone with Wi-Fi off.
2. Connect [ChatGPT](chatgpt.md) or [claude.ai](claude.md#claudeai-on-the-web-and-phone).
3. Repeat the table from step 2 with a second test photo, `test-2.jpg`. In ChatGPT, check that it asks you to confirm
   `prepare_post` and `ready_to_post` and shows the arguments.
4. [Turn Funnel off](tailscale.md#turn-it-off) and confirm the app now can't reach the connector.

## 5. Hermes (if you use it)

Install the plugin as in the [README](../README.md#use-with-hermes-agent), run
`hermes plugins doctor ~/.hermes/plugins/ready_to_post --ci`, and repeat step 2's table by asking Hermes.

## 6. Clean up

- In Immich, delete the test album and the test photos (the connector can't delete anything, so this is yours to do).
- Delete the test packages in the outbox and the `test-*.jpg` files.
- Remove `READY_TO_POST_ALBUM` from the env file and restart anything that runs the connector.
- If you made a new HTTP secret just for testing, change it now.

## What to look for before announcing

- Every step above behaved as described.
- `ready-to-post-mcp --check` gives clear messages when something is wrong. Try a wrong `IMMICH_URL` once.
- The README's setup steps worked exactly as written on your machines. Note anything you had to work out yourself,
  and add it to these docs.
