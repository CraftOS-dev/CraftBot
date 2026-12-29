# Google Analytics

Answer questions about website and app traffic (GA4), and set up what is
measured.

## Multi-account
- One connected account = one Google user. Every action accepts an optional
  `account` (email, nickname or a unique fragment). Omit it to use the
  primary account.
- One Google user often has several properties. Without `property_id` the only
  one is used; with several, `list_google_analytics_properties` shows them.
  Use the same property for the whole question.

## Essentials
- **Start with the ready-made answers.** Overview, top pages, traffic
  sources, realtime, funnel and retention cover most questions. Use
  `run_google_analytics_report` for the rest.
- **Never guess field names.** Look them up with
  `list_google_analytics_fields`. When a report says fields are
  incompatible, `check_google_analytics_fields` names the ones to drop.
- **Periods.** Default: the last 28 full days. Today is incomplete, so leave
  it out of comparisons. Use realtime for "now".
- **Users do not add up.** Never sum `activeUsers` over days or pages; ask
  for a report without that dimension.
- **Say what the numbers mean.** Give the period, the change against the
  period before, and any note in the result (hidden rows, sampling).
- **Key events** are what the user calls goals or conversions. They count
  from the moment they are created, not backwards.
- **New site.** `create_google_analytics_web_stream`, then
  `get_google_analytics_tag` gives the code for the head of every page.
  Check with realtime.
- **Custom parameters** show in reports only after
  `create_google_analytics_custom_dimension`, and only for new data.
- **Confirm first** before deleting or archiving: streams, custom
  definitions and audiences cannot be restored. A property stays in the
  trash for 35 days.
