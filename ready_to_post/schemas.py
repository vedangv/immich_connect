"""What the model sees. Shared by the Hermes plugin and the MCP server."""

READY_TO_POST_DESCRIPTION = (
    "File a Ready to Post package for posting. Give it the package folder that prepare_post returned (or that "
    "another tool wrote to the outbox). It refuses unless package.json is complete and every file matches its "
    "SHA-256. It then uploads the JPEGs to Immich (skipping any Immich already has), adds them to the 'Ready to "
    "Post' album, and, if delivery is set up, sends the images, caption, hashtags and alt text to the owner on "
    "Telegram. Safe to run again for the same package: nothing is uploaded, added or sent twice. It never posts to "
    "Instagram and never deletes anything. Use it only when the owner asks to get a post ready."
)

PREPARE_POST_DESCRIPTION = (
    "Write a Ready to Post package from JPEGs in the owner's source folder: copies the images in order (removing "
    "camera and GPS metadata, and resizing when the connector can), with the caption and one alt text per image. "
    "Uploads and sends nothing. Show the owner the result, then call ready_to_post when they say so."
)

LIST_POST_IMAGES_DESCRIPTION = (
    "List the sub-folders and JPEG images in the owner's source folder, newest first, so you can pick images for "
    "prepare_post. Read-only."
)

READY_TO_POST = {
    "name": "ready_to_post",
    "description": READY_TO_POST_DESCRIPTION,
    "parameters": {
        "type": "object",
        "properties": {
            "package_dir": {"type": "string",
                            "description": "The package folder path inside the outbox, as prepare_post returned it."},
            "post_id": {"type": "string",
                        "description": "Optional: the post_id prepare_post returned; the tool refuses any other."},
            "revision": {"type": "integer",
                         "description": "Optional: the revision prepare_post returned; the tool refuses any other."},
            "dry_run": {"type": "boolean", "description": "Only check the package; upload and send nothing."},
            "resend": {"type": "boolean",
                       "description": "Send the owner the Telegram messages again, even if they were sent. "
                                      "Immich is never uploaded to twice either way."},
        },
        "required": ["package_dir"],
    },
}

PREPARE_POST = {
    "name": "prepare_post",
    "description": PREPARE_POST_DESCRIPTION,
    "parameters": {
        "type": "object",
        "properties": {
            "images": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 20,
                       "description": "Image paths relative to the source folder, in posting order (1 to 20)."},
            "caption": {"type": "string", "description": "The Instagram caption, hashtags included."},
            "alt_text": {"type": "array", "items": {"type": "string"},
                         "description": "One alt text per image, in the same order. Optional."},
            "post_id": {"type": "string",
                        "description": "Optional short id (a-z, 0-9, -). A new revision is written if it exists."},
        },
        "required": ["images", "caption"],
    },
}

LIST_POST_IMAGES = {
    "name": "list_post_images",
    "description": LIST_POST_IMAGES_DESCRIPTION,
    "parameters": {
        "type": "object",
        "properties": {
            "folder": {"type": "string", "description": "A sub-folder of the source folder. Empty for the top."},
            "limit": {"type": "integer", "description": "At most this many images (default 200)."},
        },
        "required": [],
    },
}
