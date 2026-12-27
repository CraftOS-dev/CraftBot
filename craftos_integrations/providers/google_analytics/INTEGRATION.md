# Google Analytics: Integration Reference

GA4 through two APIs: the Data API (`analyticsdata.googleapis.com`, reports)
and the Admin API (`analyticsadmin.googleapis.com`, setup). The client was
checked request by request against Google's discovery documents.

## Before it works for users

The Google Cloud project behind CraftBot's Google sign-in needs:

1. **Google Analytics Data API** and **Google Analytics Admin API** turned on.
2. The scopes `analytics.readonly` and `analytics.edit` on its OAuth consent
   screen, and Google's verification for them. Until then Google shows an
   "unverified app" warning and limits the number of users.

Without the first, every call answers with a message that names the API and
the link to turn it on.

## Essentials

- **Scopes.** Reports need `analytics.readonly`; `analytics.edit` covers
  setup only. Users can untick single permissions on Google's page; the
  error then asks to reconnect with every box ticked.
- **Alpha parts.** Funnels (`runFunnelReport`), the tag snippet, enhanced
  measurement and audiences exist only in the `v1alpha` versions.
- **Property ids** are numbers. `G-...` is the measurement id of a web
  stream, which stream actions accept in place of the stream id.
- **Rows** arrive as names and values apart; the client joins them and turns
  numbers into numbers. Notes report thresholding, `(other)` rows and
  sampling.
- **Comparison.** The overview asks for two date ranges in one request, the
  second being the same number of days right before.
- **Retention** uses weekly cohorts, which must run Sunday to Saturday.
- **Money metrics.** A custom metric in CURRENCY needs a
  `restrictedMetricType`; the client sets `REVENUE_DATA`.
- **Outside events** go to the Measurement Protocol
  (`google-analytics.com/mp/collect`) with the stream's secret, not to a
  Google API. It answers 204 even for bad events, so `test` uses the
  checking address.
- **Quotas** are counted per property in tokens (hourly and daily). 429 is
  retried briefly, then reported.
- **Shared code.** Requests, retries and Google's error wording come from
  `providers/_google_api.py`.

## Live smoke checklist

1. Connect: Settings, Integrations, Google Analytics, Sign in.
2. "How did my site do in the last month?" → `get_google_analytics_overview`
3. "Which pages and channels bring the most visits?" →
   `get_google_analytics_top_pages`, `get_google_analytics_traffic_sources`
4. "Is anyone on my site now?" → `get_google_analytics_realtime`
5. "How many people who see pricing sign up?" →
   `run_google_analytics_funnel`
6. "Count smoke_test as a key event, then remove it" →
   `create_google_analytics_key_event`, `delete_google_analytics_key_event`
7. "Give me the tag for my site" → `get_google_analytics_tag`
