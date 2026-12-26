# Apollo.io: Integration Reference

REST API at `https://api.apollo.io/api/v1`, header `x-api-key`. The client
was checked request by request against Apollo's OpenAPI description.

## Connecting

- The user pastes an API key. A **master key** reaches every endpoint; a
  scoped key answers 403 for whatever was not ticked. Logging and changing
  calls needs a master key.
- The key acts as the workspace's longest standing admin, not as the person
  who made it. New records, emails and sequences belong to that user.
- Free workspaces need an account registered with a work email. Some
  endpoints need a paid plan, also with a master key.
- OAuth exists for approved partner apps. Apollo's hosted agent server
  registers clients by itself, but its tokens are documented for that server
  only.

## Essentials

- **Where inputs go.** Searches of people, companies, deals, emails, calls
  and news take query parameters in bracket form (`person_titles[]`,
  `revenue_range[min]`) even on POST. Contacts, accounts, tasks and reports
  take JSON.
- **People search** hides the last name and shows no email. Only enrichment
  gives them. `organization_industries[]` needs the exact lower-case name.
- **Company search** returns companies the team saved under `accounts`,
  with the company's own id in `organization_id`, and the rest under
  `organizations`. The client joins both.
- **Phones and waterfall** are answered later. The client sends
  `poll_only=true` and polls `/webhook_result/{request_id}` for up to 90
  seconds. Use the top-level `request_id_str`: the numeric id loses digits
  in JSON parsers. Results stay for 30 days.
- **Duplicates.** `create_apollo_contact` sends `run_dedupe`, which updates
  a contact that matches by email, or by name and company. Bulk creation
  leaves existing contacts as they are. Single accounts are never compared.
- **Sequences.** A touch is sent only when `status` is `approved`, so the
  client sets it. `PUT /sequences/{id}` replaces every step and nothing can
  read the steps, so step changes are left out.
- **Skipped contacts.** Adding to a sequence answers 200 even when nobody
  was added; the reasons are in `skipped_contact_ids`. Several sending
  mailboxes go as `send_email_from_email_account_id[]`.
- **Sending** is asynchronous: `send_now` queues, `email_send_status` tells
  the outcome.
- **Reports** need a date column and a user column per metric. Wrong ones
  give an empty report without an error; `report_metric` in `_shapes.py`
  holds the table from Apollo's reference.
- **Limits** are per endpoint and per minute, hour and day. A wait over one
  minute is reported instead of waited out.
- **Names in the API.** Lists are labels, deals are opportunities, sequences
  are emailer campaigns.

## Live smoke checklist

1. Connect: Settings, Integrations, Apollo.io, paste a master key.
2. "How many Apollo credits do I have?" → `get_apollo_usage`
3. "Find heads of sales at payroll companies in Singapore" →
   `search_apollo_people`
4. "Get the email of the first one" → `enrich_apollo_person` (1 credit)
5. "Save them and put them on a list called Smoke test" →
   `create_apollo_contact`, `add_to_apollo_list`
6. "Make a sequence with two emails, do not start it" →
   `create_apollo_sequence`, then `archive_apollo_sequence`
7. "Remind me to call them on Monday" → `create_apollo_tasks`
8. "Which sequence gets the most replies?" → `run_apollo_report`
