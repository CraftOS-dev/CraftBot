# Facebook Messenger: integration notes

A personal Facebook account. Messenger has no official API for personal accounts (Meta's Messenger Platform only serves Facebook Pages), so this runs on the unofficial `fbchat-v2` library (Apache-2.0, pinned to 2.4.1 in requirements.txt).

## Connecting

- Connect opens Chromium (the Playwright build CraftBot installs) at facebook.com/login with a throwaway profile. The person signs in as usual; two-factor codes and "Was this you?" checks happen in that window. CraftBot reads the facebook.com cookies once `c_user` and `xs` exist (waiting a few seconds for `datr` and `fr`), closes the window, and checks them with `dataGetHome`, which also returns the Facebook id (the account identity).
- The password never reaches CraftBot. The credential is the cookie header.
- The window needs a desktop session on the computer running CraftBot. A headless server reports that instead of hanging.

## Connection

- `fbchat-v2` starts its Go helper (`fbchat-bridge-e2ee`, built from mautrix-meta and whatsmeow). The library downloads it from the project's GitHub release on first use and refuses it unless its SHA-256 matches the sums shipped in the Python package. Cached under `%LOCALAPPDATA%/fbchat-v2/bridge/v2.4.1/` (Windows) or `~/.cache/fbchat-v2/...`.
- One helper per account carries both regular chats (Lightspeed over MQTT) and end-to-end encrypted chats. It runs in a daemon thread (`_session.py`); events cross to the listener through a thread-safe queue.
- The E2EE device keys are saved in `.credentials/messenger/<id>/e2ee_device.json`, so restarts reuse one device. Deleting that file pairs a new device on the next start.
- A session Facebook ends (password change, "log out of all sessions", checkpoint) reports `auth_required`: the listener raises and the manager pauses the account until it is connected again.

## Messages and history

- Every message seen while connected (received, sent from another device, sent by the agent) goes to `.credentials/messenger/<id>/messages.json`: 500 chats, 200 messages each.
- Encrypted chats have no readable server history. Regular chats (most group chats, older one-to-one chats) are also read from Facebook with the thread fetcher query (graphqlbatch doc 1860982147341344), merged into the log.
- The chat list comes from Facebook's thread list (doc 3336396659757871), cached 60 seconds and merged with chats seen live.
- Sending: a chat seen live keeps the channel it was seen on. A one-to-one chat known only by id goes on the encrypted channel (`<id>@msgr`, the Messenger default); if Messenger refuses that, the regular thread is used. A timeout is never retried, to avoid double sends.

## Inbound routing (listener)

- Own messages in the self-chat (chat id == account id) are `is_self_message`, except ids the agent sent (echo suppression).
- Own messages elsewhere are logged only.
- Messages from others are third-party notifications unless `self_messages_only` is set.

## Account safety

Facebook's terms do not allow automated access to personal accounts, and Meta restricts accounts that behave like bots. Keep traffic at a personal pace: no bulk messages, no messages to many strangers, no fast loops. Signing in from the same computer the person normally uses also helps.

## Not live-tested here

No Facebook account was available while building this. The library calls are covered by fakes in `tests/integrations/test_messenger_conformance.py`.
