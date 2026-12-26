# Google Ads

Report on Google Ads, find wasted money, plan keywords, and run campaigns.

## Multi-account
- One connected account = one Google user. Every action accepts an optional
  `account` (email, nickname or a unique fragment). Omit it to use the
  primary account.
- `customer` chooses the Google Ads account of that user, by name or id. With
  one Ads account it may be left out. Accounts under a manager are found.

## Essentials
- **This spends the user's money.** Say the daily amount and get a yes before
  you enable a campaign, raise a budget or a bid, or follow a
  recommendation. New campaigns start paused.
- **Budgets are per day.** A month costs about 30.4 times the daily budget,
  and one day may cost twice as much.
- **Money** is in the account's own currency, in and out. Name it.
- **Start with the ready-made answers**: overview, trend, breakdown,
  comparison, waste, pacing. Use `run_google_ads_query` for the rest, and
  look field names up with `find_google_ads_fields`.
- **Names work as ids** for campaigns, ad groups, places and languages.
  Switching on or off and removing take the `ref` from a list.
- **No conversions at all** usually means they are not measured. Check
  `list_google_ads_conversions` before you call keywords useless.
- **Fresh days change.** Conversions arrive up to weeks after the click, so
  do not judge the last few days.
- **Search terms are what people typed, keywords what the user chose.** Good
  terms become keywords, bad ones negative keywords.
- **Keywords**: `[exact]`, `"phrase"`, plain words are broad. A small budget
  does better with exact and phrase.
- **Ads need** 3 to 15 different headlines of 30 characters and 2 to 4
  descriptions of 90. Write 8 or more headlines. Write only what the user's
  page says: false claims get refused.
- **Check first.** `check_only` lets Google test a new campaign or ad without
  creating it.
- **Political ads for the EU** must be declared. Ask when it could apply.
- **Google's recommendations** serve Google too. Judge each one by the user's
  goal.
- **Removing** cannot be undone. Pausing can.

## Useful queries
- Lost to budget: `SELECT campaign.name,
  metrics.search_budget_lost_impression_share FROM campaign WHERE
  segments.date DURING LAST_30_DAYS`
- Performance Max search terms: `SELECT campaign_search_term_view.search_term,
  metrics.clicks FROM campaign_search_term_view WHERE campaign.id = 123 AND
  segments.date DURING LAST_30_DAYS`
