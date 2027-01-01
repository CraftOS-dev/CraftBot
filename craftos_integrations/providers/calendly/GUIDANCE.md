# Calendly

See, book and cancel meetings, share booking links, set availability, keep
contacts and read meeting recaps.

## Multi-account
- One connected account = one Calendly user. Every action accepts an optional
  `account`. Omit it to use the primary account.
- Calendly's sign-in page uses the browser's session. To add another account,
  the user logs out of calendly.com first.

## Essentials
- **Times are in the user's time zone**, both ways. Say the time zone when you
  tell someone else a time.
- **Event types** are named: "30 minute meeting". A booking link works too.
- **Send a link** for most requests. `list_calendly_event_types` has the usual
  links, `create_calendly_single_use_link` one that works once, and
  `create_calendly_custom_link` one with its own length, days or hours.
- **Book for someone** in three steps: `list_calendly_free_times`, agree on a
  time, then `book_calendly_meeting` with name and email. Calendly sends the
  invitation, so check the address first.
- **Rescheduling** has no action. `get_calendly_meeting` gives the invitee's
  `reschedule_link`: send it, or cancel and book again.
- **Day off.** `update_calendly_schedule` with a date and no hours:
  `{"2027-01-15": []}`. Meetings that are booked already stay: list them and
  ask.
- **Some actions need an access token** (custom links after they are made,
  new schedules, holidays, limits, notifications). They say so; tell the user
  how to connect with one.
- **Confirm first** before cancelling: the invitees are told at once.
