# Calendly: Integration Reference

REST API at `https://api.calendly.com`. Spec:
`https://developer.calendly.com/openapi/calendly-api.yaml`. Every request was
checked against it.

## Essentials

- **Two ways in.** A personal access token goes to the API. The one-click
  sign-in (every install registers itself at `calendly.com/oauth/register`,
  PKCE, no secret) gives permissions such as `mcp:scheduling:write`, which open
  only the hosted server `mcp.calendly.com`. Its tools stand for API calls one
  to one, and `_hosted.py` holds the table.
- **What sign-in cannot do.** Creating or changing schedules, holidays,
  limits, notifications, one-off meetings, listing or changing custom links,
  and changing recaps have no tool. The action asks for a token connection.
- **Tool inputs** are not published. The client reads them from the tool list
  and puts ids, filters and body fields where the tool wants them.
- **Identity.** The last part of `uri` in `GET /users/me`.
- **Everything is an address.** References are full addresses such as
  `https://api.calendly.com/event_types/ABC`. Actions show the last part.
- **Tokens** from sign-in live two hours; refresh tokens are single use.
- **Limits.** 500 requests a minute (50 on the free plan).
  `X-RateLimit-Reset` is a number of seconds. Booking for others: 5 a day on
  the free plan, 100 a day on paid ones.
- **Free times** come for 7 days a call and never from the past. The client
  asks up to 31 days in steps.
- **Schedules** are sent with all their rules, so the client keeps the days
  that were not named.
- **Plans.** Routing forms need Teams, recaps need Notetaker, contacts need a
  plan with the Contacts API. 403 says so.
- **No reschedule and no delete** for event types in the API.
- **No listener.** Calendly sends events to public webhooks only.

## Live smoke checklist

1. Connect: Settings, Integrations, Calendly, Use OAuth Instead.
2. "What meetings do I have this week?" → `list_calendly_meetings`
3. "Give me my booking links" → `list_calendly_event_types`
4. "When can people book me next week for 30 minutes?" →
   `list_calendly_free_times`
5. "Make a link for Ada that works once" → `create_calendly_single_use_link`
6. "Book Thursday 14:00 for me@example.com" (your second address) →
   `book_calendly_meeting`
7. "Cancel that meeting" → `cancel_calendly_meeting`
8. Connect again with a token. "I am off on 15 January" →
   `update_calendly_schedule`
9. "Make a 45 minute link for the week of 11 January" →
   `create_calendly_custom_link`
