# Apollo.io

Find companies and people, get their contact data, and run outreach and
deals in the user's Apollo workspace.

## Multi-account
- One connected account = one Apollo workspace. Every action accepts an
  optional `account` (email, nickname or a unique fragment). Omit it to use
  the primary account.
- `account` always chooses the connection. A company saved in Apollo is a
  `saved_account`.

## Essentials
- **People, contacts, saved accounts.** People and companies are Apollo's
  database. Contacts and saved accounts are what the team saved. Sequences,
  tasks, emails and lists take contacts only.
- **From search to outreach.** Search (free, no emails), let the user pick,
  enrich the picked ones, save them as contacts, then email them or add them
  to a sequence.
- **Credits cost money.** Say the price first when it is more than a few
  credits: 1 per person or company, 8 per phone number, 1 per page of
  company results. Never enrich a whole result page unasked.
  `get_apollo_usage` shows what is left.
- **Outreach goes to real people.** Show the text and the number of people,
  and get a yes, before `send_apollo_email`, `activate_apollo_sequence`, or
  `add_to_apollo_sequence` on an active sequence.
- **Emails come from the user's mailbox** linked in Apollo. Keep them short
  and personal. Respect people marked unsubscribed.
- **Names work as ids** for stages, lists, sequences, mailboxes, users and
  custom fields. Ids are needed for deals, tasks, calls and companies.
- **Later results.** Phone numbers can take minutes. When the answer has
  `request_ids`, ask `get_apollo_enrichment` later instead of enriching
  again: that costs credits a second time.
- **Merging and archiving** cannot be undone. Confirm first.

## Report metrics
Percentages are 0 to 100.
- Emails: `num_emails_sent`, `num_emails_delivered`,
  `percent_emails_opened_tracked`, `num_emails_replied`,
  `percent_emails_replied`, `percent_emails_bounced`, `num_contacts_emailed`
- Calls: `num_phone_calls`, `num_phone_calls_connect`,
  `percent_phone_calls_connect`
- Meetings: `num_all_meetings_scheduled`, `num_meetings_attended`
- Tasks: `num_tasks_completed`, `overdue_tasks`
- Contacts and accounts: `num_contacts`, `num_accounts`,
  `num_contacts_added_to_sequence`
- Deals: `num_opportunities`, `pipeline_amount`, `num_won`, `won_amount`,
  `percent_win_rate`, `avg_salescycle_days`
