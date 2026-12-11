# Connect ChatGPT

ChatGPT calls connectors from OpenAI's servers, so the connector has to be reachable from the internet. With Tailscale
Funnel you can do that without exposing Immich or opening a port on your router. Read the
[security notes](../README.md#security-what-you-are-exposing) first.

ChatGPT can only use photos that are already in the source folder on your homelab. It can't take a photo you attach
in the chat.

## 1. Run the connector on your homelab with Funnel

Follow [Reach the connector with Tailscale](tailscale.md): set it up, start it, and turn on Funnel. You end up with a
URL like:

```
https://<homelab>.<your-tailnet>.ts.net/mcp/<your secret>
```

Keep it private. Anyone with this URL can use the connector.

## 2. Add it to ChatGPT

Custom MCP servers in ChatGPT need developer mode, which depends on your plan and, on a work plan, on your admin.

1. Sign in to ChatGPT on the web and turn on **Developer mode** in its settings, if your account asks for it.
2. Go to [chatgpt.com/plugins](https://chatgpt.com/plugins).
3. Click **+**, then **Add custom MCP server**.
4. Name it Ready to Post. You can add a description, such as "Files my Instagram posts in Immich and sends them to me
   on Telegram."
5. Under **Connection**, paste your URL into **Server URL**.
6. For authentication, choose **No authentication**. The secret in the URL is what keeps strangers out.
7. Read the warning and choose **I understand and want to continue**, then **Create as a plugin**.
8. Install the plugin so you can use it in chats.

ChatGPT's menus change from time to time. If these names don't match what you see, OpenAI's
[developer mode guide](https://developers.openai.com/api/docs/guides/developer-mode) has the current steps.

## 3. Use it

In a new chat, type `@`, pick Ready to Post, and ask, for example: "List the photos I have to post."

ChatGPT treats `list_post_images` as read-only and runs it without asking. It asks you to confirm `prepare_post` and
`ready_to_post`, and shows you the arguments first. Check the caption and the images there. Don't choose to remember
the approval for `ready_to_post`, so you see each upload before it happens.

If you change the connector later (a new version, a new tool), open the plugin's details in ChatGPT's settings and
refresh it so ChatGPT picks up the change.

## Turn it off

Uninstall or delete the plugin in ChatGPT, then [turn Funnel off](tailscale.md#turn-it-off).
