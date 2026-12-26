# Google Search Console: Integration Reference

Two APIs: Search Console (`searchconsole.googleapis.com`) and Site
Verification (`www.googleapis.com/siteVerification/v1`). The client was
checked request by request against Google's discovery documents.

## Before it works for users

The Google Cloud project behind CraftBot's Google sign-in needs:

1. **Google Search Console API** and **Google Site Verification API** turned
   on.
2. The scopes `webmasters` and `siteverification` on its OAuth consent
   screen, and Google's verification for them. Until then Google shows an
   "unverified app" warning and limits the number of users.

Without the first, every call answers with a message that names the API and
the link to turn it on.

## Essentials

- **Two kinds of property.** `sc-domain:acme.com` covers every subdomain and
  protocol and is verified by DNS only. `https://acme.com/` covers addresses
  that begin with it; the slash at the end belongs to the name.
- **Enum forms.** The reference uses `searchAppearance`, the discovery
  document `SEARCH_APPEARANCE`. Google takes both; the client sends the first.
- **Days are Pacific time.** Final numbers take about three days, so the
  default period ends three days ago. `fresh` asks for the unfinished days
  too, and the answer then says from when on it is still counting.
- **Hours** exist for ten days and need `dataState: hourly_all`.
- **Discover and Google News** have no queries and no position. AI Overviews
  and AI Mode numbers (`scope: generativeAi`) exist since 18 May 2026 for
  web, lens and discover. The split by brand name exists since February 2026
  for larger sites only, and cannot be combined with a query filter.
- **Several values** in one filter work for country and device only.
- **Rows.** 25,000 per request, 50,000 per day and search type. Groups by
  query and page together are the expensive ones; Google's load limit
  answers "quota exceeded" and frees up after 15 minutes.
- **Inspection** reads what Google knows, not the live page. Limits: 2,000
  per site and day, 600 per minute. `find_unindexed` therefore skips pages
  that had impressions in the last 28 days.
- **Sitemap files** are read straight from the website, also zipped ones and
  sitemap indexes (up to 50 files).
- **Verification ids** arrive percent-encoded and go into the path as they
  are.
- **Verifying is not adding.** The client also adds the site to Search
  Console after it is verified.
- **Shared code.** Requests, retries and Google's error wording come from
  `providers/_google_api.py`.

## Live smoke checklist

1. Connect: Settings, Integrations, Google Search Console, Sign in.
2. "How does my site do on Google?" → `get_search_console_overview`
3. "What changed since last month?" → `compare_search_console_periods`
4. "Which searches could bring more clicks?" →
   `find_search_console_opportunities`
5. "Is my pricing page indexed?" → `inspect_search_console_page`
6. "Which of my pages are missing from Google?" →
   `find_search_console_unindexed_pages`
7. "Submit my sitemap" → `submit_search_console_sitemap`
8. "Add test.acme.com" → `add_search_console_site`, then
   `remove_search_console_site`
