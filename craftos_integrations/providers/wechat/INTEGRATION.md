# WeChat: Integration Reference

Personal WeChat through Tencent's iLink bot API, the channel Tencent ships
as the "WeChat ClawBot" plugin. QR login, HTTP long-poll for inbound
messages, no public URL. Protocol source: Tencent's MIT-licensed
`@tencent-weixin/openclaw-weixin` package (`docs/protocol.md`).

## Essentials

- **Identifiers.** Account identity is the bot id (`<hex>@im.bot`),
  lowercased. WeChat user ids are opaque strings; the owner's
  id is on the credential (`owner_user_id`), so never ask the user for it.
  Message ids are uint64 values handled as strings. Media ids are
  `<message_id>:<item index>` and are minted by this integration.
- **Owner vs others.** The listener marks a message as the owner's
  (`is_self_message`) only when `from_user_id` equals the `owner_user_id`
  the QR login returned. Anyone else reaches the host as a third party.
- **Reply path.** Every inbound message carries a `context_token` that
  outbound sends echo. The latest one per user is kept in memory and in the
  listener cursor (`.credentials/_cursors/wechat.json`), so it survives a
  restart while listening is on. A send that fails with code -14 is retried
  once without the token, as the official clients do.
- **Delivery window (community-observed, not documented by Tencent).** The
  user must write first; bot messages stop being accepted about 24 hours
  after the user's last message; about 10 bot messages are accepted per user
  message.
- **Session expiry.** Code -14 from `getupdates` means the bot token is
  stale. The listener marks the account expired and fails fast without
  further calls; the user is then told to reconnect it. Only a new QR scan
  (a new token) clears it. Retrying does not help.
- **Version header.** The backend identifies clients by the official
  plugin's version (`base_info.channel_version`, `iLink-App-ClientVersion`).
  This client sends `2.4.10/craftos` (`PLUGIN_VERSION` in `client.py`). If
  logins or sends start failing as "unsupported", bump it to the current
  stable plugin release.
- **QR login.** `get_bot_qrcode` is sent with an empty `local_token_list`,
  so re-scanning always issues a fresh token (this is also how an expired
  account reconnects: same bot id, the credential is updated in place). The
  phone may show a number the user must type into the connect dialog
  (`need_verifycode`); after 3 expired or blocked QR codes the login stops.
- **Media.** Files go through Tencent's CDN, encrypted with AES-128-ECB
  (PKCS#7) under a random per-file key. Received media references are kept
  in memory for the latest 200 items, so they cannot be downloaded after a
  restart. 100 MB per file both ways. Outbound voice is not supported
  (iLink expects SILK audio).
- **History.** WeChat has no history or contacts API. `list_wechat_messages`
  and `list_wechat_contacts` read an in-memory log of the latest 200
  messages since startup.
- **Account eligibility.** Tencent opens the ClawBot feature only to WeChat
  accounts registered with a mainland China (+86) number, in a gradual
  rollout (Hong Kong reportedly being added). Other accounts get "This
  account does not support using this feature" on the phone after the
  scan (reported on Tencent's repo as openclaw-weixin issue #122).
  Nothing on our side can change it. The requirement is shown in the
  connect help and under the QR code.
- **Scope.** Direct chats only. The bot cannot join groups, message the
  user's contacts, or read other chats.
