# Google Search Console

See how a website does in Google Search, find and explain indexing problems,
and manage sitemaps and site ownership.

## Multi-account
- One connected account = one Google user. Every action accepts an optional
  `account` (email, nickname or a unique fragment). Omit it to use the
  primary account.
- `site` chooses the website. Say `acme.com`; the matching property is found.
  With one site it may be left out.

## Essentials
- **Start with the ready-made answers.** Overview, top queries, top pages,
  page report, trend, comparison and opportunities cover most questions. Use
  `run_search_console_report` for the rest.
- **"My traffic dropped."** Look at the trend first, then
  `compare_search_console_periods` by page and by query, then inspect the
  pages that lost the most. A drop everywhere at once points to a technical
  problem or a Google update.
- **What to write or improve.** Opportunities, new queries, fading pages
  and rival pages each answer that from another side. Name the page and the
  search, and what to change on it.
- **"Why is my page not on Google?"** `inspect_search_console_page` gives the
  reason. For the whole site use `find_search_console_unindexed_pages`.
- **Nobody can order Google to index a page.** Fix the cause, submit the
  sitemap again, and give the user the `open_in_search_console` link: the
  Request indexing button there works for single pages.
- **Position** counts from 1; smaller is better. `position_gain` above zero
  means it went up. Percentages are 0 to 100.
- **Google hides rare searches.** The clicks of all queries together are
  fewer than the total. That is normal; say so when the user adds them up.
- **Numbers are final after about three days**, and reach back 16 months. The
  default period ends at the last final day.
- **New site.** `add_search_console_site`, put the shown record or tag in
  place (another connected integration may be able to), then
  `verify_search_console_site`.
- **Confirm first** before removing a site, an owner or a sitemap.
