---
name: ready-to-post
description: Get an Instagram post ready: build it from the owner's photos, file it in Immich's "Ready to Post" album and send it to the owner on Telegram.
---

# Ready to Post

Use this only when the owner asks you to get a post ready for Instagram.

1. If the owner has not named the images, call `list_post_images` and help them choose (up to 20, in posting order).
2. Call `prepare_post` with the images, the caption (hashtags included) and one alt text per image. It returns
   the `package_dir`, `post_id` and `revision`. Nothing is uploaded or sent yet.
3. Show the owner the caption, alt text and image list. Call `ready_to_post` only when they say to, with that
   `package_dir`, `post_id` and `revision`.
4. Read the answer.
   - `status: complete`: tell the owner it is in the Ready to Post album (and sent on Telegram, if delivery is on).
     Do not send it again.
   - `status: partial`: say which images failed (`images[].error`) and that running it again is safe. Do not
     work around it.
   - `status: refused`: tell the owner the reason. Never edit files in the outbox; prepare a new package instead.
   - `status: error`: say what `error` says. If the answer holds a `reply` field, put that text in your reply to the
     owner exactly as it is.
5. The owner posts to Instagram by hand. There is no Instagram login and nothing posts for you.
