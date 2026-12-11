# Reach the connector with Tailscale

Claude Desktop and Claude Code on your own computer don't need any of this. Read on if you want to use the connector
on your homelab from ChatGPT, claude.ai, or other computers.

Tailscale offers two ways to share a service:

| | Tailscale Serve | Tailscale Funnel |
|---|---|---|
| Who can reach it | Only devices in your tailnet | Anyone on the internet who has the URL |
| Use it for | Claude Code on your other computers | ChatGPT and claude.ai, which call from their own servers |
| Immich exposed? | No | No, only the connector's endpoint |

## Run it on your homelab

1. **[Set up the connector](setup.md)** on the homelab, with `IMMICH_URL=http://127.0.0.1:2283/api` if Immich runs on
   the same machine.
2. **Add the HTTP settings** to `~/.config/ready-to-post/env`:

   ```sh
   READY_TO_POST_HTTP_SECRET=<a long random secret>
   READY_TO_POST_ALLOWED_HOSTS=<homelab>.<your-tailnet>.ts.net
   ```

   Make the secret with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. Your machine's full
   MagicDNS name is in the Tailscale admin console under **Machines**, or run
   `tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))'`. Then run
   `set -a; . ~/.config/ready-to-post/env; set +a; ready-to-post-mcp --check --http`.
3. **Start the server** so it keeps running. The systemd user unit in
   [`contrib/ready-to-post-mcp.service`](../contrib/ready-to-post-mcp.service) does this:

   ```sh
   mkdir -p ~/.config/systemd/user
   cp contrib/ready-to-post-mcp.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now ready-to-post-mcp
   loginctl enable-linger "$USER"        # keep it running when you log out
   systemctl --user status ready-to-post-mcp
   ```

   It listens on `127.0.0.1:8765` only, so nothing outside the machine can reach it until you use Serve or Funnel.
   Its only address is `/mcp/<secret>`; everything else answers 404. It never logs request paths, so the secret
   stays out of logs.
4. **Check it locally:**

   ```sh
   set -a; . ~/.config/ready-to-post/env; set +a
   curl -s -X POST "http://127.0.0.1:8765/mcp/$READY_TO_POST_HTTP_SECRET" \
     -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
     -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | head -c 300; echo
   ```

   You should see the three tool names.

## Share it inside your tailnet with Serve

```sh
sudo tailscale serve --bg --https=443 http://127.0.0.1:8765
tailscale serve status
```

Your URL is `https://<homelab>.<your-tailnet>.ts.net/mcp/<secret>`, reachable only from your own devices.

## Open it to the internet with Funnel

ChatGPT and claude.ai need this. Read the [security notes](../README.md#security-what-you-are-exposing) first.

1. In the [Tailscale admin console](https://login.tailscale.com/admin), make sure **MagicDNS** and **HTTPS
   certificates** are on (under **DNS**).
2. Allow Funnel for the homelab. In **Access controls**, your policy needs a `nodeAttrs` entry with the `funnel`
   attribute for this machine. The first time you run the command below, Tailscale prints a link that adds it for you.
3. Turn it on:

   ```sh
   sudo tailscale funnel --bg --https=443 http://127.0.0.1:8765
   tailscale funnel status
   ```

4. Test it from outside your tailnet, for example from your phone with Wi-Fi off, or with the `curl` above using
   `https://<homelab>.<your-tailnet>.ts.net/mcp/<secret>`. The first request can take a minute while the
   certificate is issued.

Funnel only uses ports 443, 8443 and 10000. On macOS it needs the open-source `tailscaled`, not the App Store app,
which is one more reason to run this on a Linux homelab.

## Turn it off

```sh
sudo tailscale funnel --https=443 off      # stop public access
sudo tailscale serve --https=443 off       # stop tailnet access
systemctl --user stop ready-to-post-mcp    # stop the server
```

To change the secret, edit `READY_TO_POST_HTTP_SECRET`, run `systemctl --user restart ready-to-post-mcp`, and update
the URL in each app.
