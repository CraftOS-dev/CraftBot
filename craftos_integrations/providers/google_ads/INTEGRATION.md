# Google Ads: Integration Reference

REST API v26 at `googleads.googleapis.com`. Every request, and every field
name in every report query, was checked against Google's discovery document.

## Before it works for users

**No developer token is needed.** Google ended them on 9 September 2026.
Access now belongs to the Google Cloud project behind CraftBot's Google
sign-in. That project needs:

1. The **Google Ads API** turned on. This gives Test access: test accounts
   only.
2. **Explorer access** for real accounts: 2,880 operations per day for all
   users together. Asked for on the Google Ads API Overview page of the
   Google Cloud console; mostly approved at once. Keyword planning does not
   work at this level.
3. **Basic access** for keyword planning and 15,000 operations per day. It
   needs brand verification of the project first. Standard access has no
   daily limit.
4. The scope `adwords` on the OAuth consent screen, and Google's
   verification for it. Until then Google shows an "unverified app" warning
   and limits the number of users.

Without the first, every call answers with a message that names the API and
the link to turn it on. Missing access levels are explained in the same way.

## Essentials

- **Accounts.** `listAccessibleCustomers` gives what the user opens directly.
  Each of those is asked for the accounts under it. `login-customer-id`
  names the account a request goes through; a wrong one is refused.
- **Refs.** A `ref` is the resource name without the account:
  `adGroupAds/12~34`. Its first word decides which operation changes it.
- **Money** is in millionths in the API and in the account's currency here.
- **Rows without traffic** stay in a report as long as no segment is
  selected. A date in WHERE alone does not count as one.
- **One step.** A campaign with budget, places, keywords and ads goes in one
  `googleAds:mutate` with temporary negative ids: all or nothing. Adding
  keywords uses partial failure instead, and reports what was refused.
- **Bidding updates** name a field of the new strategy in `updateMask`, also
  when it has no options, or the strategy does not change.
- **Texts.** Google counts wide letters (Japanese, Chinese, Korean) twice.
- **EU political ads.** `containsEuPoliticalAdvertising` is required for a
  new campaign.
- **Errors.** The message on top is always "Request contains an invalid
  argument". The reason is in `details[].errors[]`.
- **Offline conversions** need the Data Manager API: since 15 June 2026 new
  projects are refused here.
- **Versions** live about a year. v26 came out in October 2026. To move on,
  change `API` in `client.py` and check the requests against the new
  discovery document.
- **Shared code.** Requests, retries and the general Google errors come from
  `providers/_google_api.py`.

## Live smoke checklist

1. Connect: Settings, Integrations, Google Ads, Sign in.
2. "Which Google Ads accounts do I have?" → `list_google_ads_accounts`
3. "How are my ads doing?" → `get_google_ads_overview`
4. "Where do I waste money?" → `find_google_ads_waste`
5. "Will I stay in budget this month?" → `get_google_ads_budget_pacing`
6. "Give me keyword ideas for running shoes in Malaysia" →
   `get_google_ads_keyword_ideas` (Basic access)
7. "Prepare a search campaign for my shoes with 5 a day, only check it" →
   `create_google_ads_search_campaign` with `check_only`
8. The same without `check_only`, then "remove it" →
   `remove_google_ads_items`
