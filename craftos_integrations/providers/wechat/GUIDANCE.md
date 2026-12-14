# WeChat

Personal WeChat through Tencent's WeChat ClawBot channel. The owner talks
to you in a WeChat chat with the bot, and you answer in that chat.

## Multi-account
- One connected account = one WeChat ClawBot binding (a bot id ending in
  `@im.bot`, owned by the WeChat user who scanned the QR code). Every
  WeChat action accepts an optional `account`; omit it to use the primary.
- When a message arrives, reply through the account it arrived on.

## Essentials
- **Replying:** use `send_wechat_message` and leave `to_user_id` out; it
  goes to the owner. Markdown renders.
- **Keep replies to one message.** WeChat accepts only about 10 bot
  messages per user message, so never send progress updates as separate
  messages. For long work, call `set_wechat_typing` first, then send one
  final answer.
- **You cannot start a conversation cold.** WeChat delivers bot messages
  only after the user has written in the chat, and stops about 24 hours
  after their last message. `get_wechat_account_info` shows how long ago
  the owner last wrote; if it is near or past 24 hours, say so and reach
  the user another way instead of retrying.
- **Files:** `send_wechat_file` with an absolute path. Images and videos
  arrive as native photos and videos.
- **Received media:** each `[Attachment: …]` line names a `media_id`; fetch
  it with `download_wechat_media(media_id, save_dir)`. Voice notes are SILK
  audio; their transcript, when WeChat provides one, is already in the
  message text.
- **Truncated messages:** read the full text with `get_wechat_message`.
- **What the bot cannot do:** it is its own identity, not the user's WeChat
  account. It cannot message the user's contacts, join or read group
  chats, read other chats, or post to Moments.
- **Who can connect:** WeChat offers this connection only to accounts
  registered with a mainland China (+86) phone number. If the user says
  WeChat showed "This account does not support using this feature" after
  scanning, their account is not eligible; nothing in CraftBot can change
  that, so suggest another messaging integration.
- **Session expired:** when an action says the WeChat session expired, the
  user must reconnect WeChat in Settings by scanning a new QR code.
  Retrying will not help.
