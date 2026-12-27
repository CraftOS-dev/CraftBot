# Commenting on agent text

Select text in an agent message and an **Add to chat** pill appears, centered
above the selection's first line, as in Codex. Pressing it opens a comment
card below the end of the passage, which stays highlighted while the card is
open. Adding the comment counts it in a **3 comments** pill in the input's
controls row and moves focus to the input. Comment on as many passages as you
like, then write your message (or leave it empty) and send: one message
carries your text and every comment under its passage.

In the card:

- **Enter** or **Add comment** adds the comment. The button is off until there
  is a comment.
- **Shift+Enter** adds a line.
- **Escape** or **Cancel** closes the card without adding.
- A click outside closes an empty card. A card with a comment stays open, so a
  half-written comment is never lost.

The pill sits beside the reasoning picker, so the input never grows with the
comments. It opens their list, in the order added: each shows its passage (one
line) and the comment (two lines), with **×** to remove it, and **Clear all**
removes them all. The comments stay with the chat (switching chats and
reloading keep them) until the message is sent.

Comments count as something to send, like text: Send is on while any are
queued, even with an empty input, and during a run it takes Stop's place until
they are sent or removed.

The hover **Reply** action on an agent bubble works differently: it puts the
whole message in a quote card above the input, and the next message you send
replies to it. The card's **×** removes it.

What can be quoted:

- Agent messages: any part of one, including several paragraphs, list items
  and code. A selection must stay within one message.
- Not your own messages, and not an agent message whose options still wait for
  a choice. Neither offers Reply either.

When the pill shows and hides:

- **Mouse, pen and touch.** It appears once the pointer is released, never
  mid-drag. A long-press selection shows it when the system takes the touch
  over, and dragging the selection handles moves it.
- **Keyboard.** Selections such as Shift+Arrow and select-all show it as soon
  as the selection changes.
- **Hiding.** It hides when the selection is cleared (a click elsewhere) or on
  Escape. A new selection brings it back.

The pill and the card follow the text while the chat scrolls or the window
resizes. Each prefers its side of the passage (the pill above, the card below)
and takes the other when there is no room, and both stay inside the chat. The
pill hides once the whole passage is out of view; the card stays, so the
comment is never lost.

## Sending

Comments go out inside the message's text, as markdown (`withComments` in
`features/quote/comments.ts`): your text first, then each passage as a quote
followed by its comment.

```text
Please revise the plan with these.

> Fushimi Inari before the crowds arrive

Too early for us, start at 9.

> Book the ryokan at least a month ahead

Can you find one near Gion?
```

The agent reads exactly what your bubble shows (quotes rendered as quote
blocks), the stored message keeps it, and the terminal UI shows the same text.
Nothing in the wire format or the backend changed. A message that fails to
send comes back to the input with its comments in its text, as any failed
message does.

Reply still travels as the message's `replyContext.originalMessage`: the
backend (`app/ui_layer/adapters/browser_adapter.py`) appends the whole message
under `[REPLYING TO PREVIOUS AGENT MESSAGE]:` and the bubble shows it as a
callout above the text. Reply and comments can go in the same message.

The passage is plain text, as the user saw it (`Selection.toString()`, which
keeps line breaks), not the message's markdown source.

Codex counts its queued notes the same way ("2 annotations"), but keeps their
passages highlighted in the transcript with numbered badges, edits a note from
its badge, and sends notes as a separate structured block. Here the pill's
list shows each passage, a passage stays highlighted only while its card is
open, and the comments are part of the message itself, so nothing is lost
between the screen and the agent. Codex's clear-all × beside the count drops
every note in one click; Clear all here sits inside the list.

## Every platform

The desktop app (Tauri) renders the UI in the system webview: WebView2
(Chromium) on Windows, WKWebView (WebKit) on macOS and WebKitGTK on Linux. The
browser UI runs in any of those engines and in Firefox. The feature uses only
standard APIs that behave the same in all of them:

- Pointer events and `selectionchange` on `document`, not mouse-only events, so
  pen, touch and keyboard selection work.
- Pressing the pill leaves the selection alone. Chromium and WebKit already do
  for a button (both tested); the pill also cancels its `mousedown` default so
  every engine does.
- Positioning from the passage's own client rectangles in viewport
  coordinates, with the pill and the card portalled to `<body>` and
  `position: fixed`. No scroll box clips them and browser zoom never offsets
  them. Empty line-end rectangles are ignored.
- The passage is kept as a `Range`, which outlives the page selection that
  focusing the comment field clears. It is highlighted with the CSS Custom
  Highlight API (Chromium 105+, Safari and WKWebView 17.2+, Firefox 140+).
  Older engines show no highlight; everything else works.
- A triple-click in Chromium selects up to the start of the next block, which
  can sit in the next message. An edge outside the message counts when it adds
  no text.

## Code structure

Paths are relative to `app/ui_layer/browser/frontend/src/`:

- `features/quote/quotableSelection.ts` reads the page selection: plain DOM, no
  React. A message opts in by spreading `quoteSourceProps` on its text element.
  `readQuotableSelection` returns the text, `Range` and geometry of a selection
  inside one such element, or null; `measure` re-measures a passage.
- `features/quote/useQuotableSelection.ts` follows the selection through
  pointer, keyboard, scroll and resize events, and returns the current
  quotable selection.
- `features/quote/placement.ts` places a floating box beside a passage; the
  pill and the card share it.
- `features/quote/QuoteSelectionButton.tsx` is the pill.
- `features/quote/CommentPopover.tsx` is the comment card;
  `features/quote/quoteHighlight.ts` keeps its passage highlighted.
- `features/quote/SelectionComment.tsx` joins them: the pill until it is
  pressed, then the card for that passage.
- `features/quote/QuoteCard.tsx` is a quote card: Reply's message above the
  input, or a passage with its comment. `features/quote/CommentsButton.tsx` is
  the comments pill and its list of those cards.
- `features/quote/comments.ts` writes the comments into the sent message.
- `pages/Chat/ChatMessage.tsx` marks quotable agent bubbles.
  `components/Chat/Chat.tsx` mounts `SelectionComment` over its timeline, keeps
  the comments (`UI_STATE.chat.comments(sessionId)`) and sends them with the
  next message. Every chat gets the feature, including an Agent App's
  chat panel; each chat only answers selections in its own timeline.

## Verification

`tests/quote-selection.*` mounts the real chat, store and message UI against an
offline transport. It covers:

- mouse drag, triple-click, keyboard or handle selection, Escape and click-away;
- the pill's and the card's placement, and how both follow scrolling;
- the card's focus, highlight, Enter, Shift+Enter, Add comment, Escape,
  Cancel and click-outside rules;
- the Send and Stop buttons with comments queued, idle and during a run;
- several comments and an overall message going out as one message, the pill's
  count and list, comments alone, removing one, Clear all, and keeping them
  across a reload;
- line breaks across paragraphs;
- refusing user messages, cross-message selections and option messages;
- Reply and removing its quote;
- the sent text, Reply's `replyContext`, and the echoed bubble.

From the frontend directory:

```bash
npx tsc --noEmit
npx playwright test tests/quote-selection.test.ts
```

The suite runs in Chromium: the engine of Chrome, Edge and the Windows desktop
app. Clicks on the pill are held like a person's (120 ms), so a press that
cleared the selection would fail them.

Verified on 2026-12-20 in WebKit too: the same flow ran in a native WKWebView,
the view the macOS desktop app embeds, on macOS 26.6. Selections and clicks
there were real AppKit mouse events, and Escape a real key event. Linux's
WebKitGTK shares the engine but was not run, and neither were Firefox or
phones (the UI only accepts `localhost` connections).

To repeat the WebKit check by hand, run `npm run dev`, open
`/tests/quote-selection.html` in Safari (same engine as the macOS app), select
part of an agent message, press **Add to chat**, add a comment, and send.
