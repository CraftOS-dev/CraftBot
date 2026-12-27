"""Apollo.io operations: schemas over ApolloClient.

No operation declares an ``account`` input: the host injects it to choose the
Apollo.io key. Apollo's own "accounts" (saved companies) are therefore called
``saved_account`` here.

Left out on purpose:

- Deleting contacts, accounts and deals: Apollo's API has no such call.
- Editing the steps of a sequence: the API replaces every step at once and
  offers no way to read them first. A new sequence is the safe way.
- Apollo's own assistant (``/agents``): a second agent that spends credits.
- Export of every conversation: Apollo mails it to a team member.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._shared import client_op


def _p(kind: str, description: str, example: Any, required: bool = False) -> Dict:
    schema: Dict[str, Any] = {
        "type": kind,
        "required": required,
        "description": description,
        "example": example,
    }
    if kind == "array":
        item = example[0] if example else ""
        schema["items"] = {"type": "object" if isinstance(item, dict) else "string"}
    return schema


PEOPLE = "apollo_people"
COMPANIES = "apollo_companies"
CONTACTS = "apollo_contacts"
ACCOUNTS = "apollo_accounts"
DEALS = "apollo_deals"
LISTS = "apollo_lists"
SEQUENCES = "apollo_sequences"
EMAILS = "apollo_emails"
TASKS = "apollo_tasks"
CALLS = "apollo_calls"
TEAM = "apollo_team"
MAIN = "apollo"

_ID = "66e34b81740c50074e3d1bd4"
_PAGING = {
    "limit": _p("integer", "Results (default 25, max 100).", 25),
    "page": _p("integer", "Page number.", 1),
}
_CONTACT = _p("string", "Contact id, or a saved contact's email.", _ID, True)
_CONTACT_LIST = _p(
    "array", "Contact ids, or saved contacts' emails.", ["ava@acme.com"], True
)
_CUSTOM = _p("object", "Custom fields by label.", {"Plan": "Team"})
_OWNER = _p("string", "User who owns it: email, name, id or me.", "ann@acme.com")
_SAVED = _p("string", "Saved account: id, name or domain.", "acme.com")

# Filters about the company, shared by the people and the company search.
_COMPANY = {
    "employees": _p("array", "Head count ranges.", ["11-50", "51-200"]),
    "industries": _p(
        "array",
        "Exact Apollo industry names, lower case.",
        ["information technology & services"],
    ),
    "technologies": _p("array", "Technologies in use.", ["salesforce"]),
    "hiring_for": _p("array", "Job titles they are hiring for.", ["sales manager"]),
    "revenue_min": _p("integer", "Yearly revenue in USD, from.", 1000000),
    "revenue_max": _p("integer", "Yearly revenue in USD, to.", 50000000),
    "similar_to_companies": _p(
        "array", "Company ids to find lookalikes of.", ["5e66b6381e05b4008c8331b8"]
    ),
}
_REVEAL = {
    "phone": _p("boolean", "Also get phone numbers (8 credits each).", False),
    "personal_email": _p("boolean", "Also get personal emails.", False),
    "waterfall": _p(
        "boolean",
        "Ask other data vendors too when Apollo has nothing. Costs more.",
        False,
    ),
}


def _people() -> List[Operation]:
    return [
        client_op(
            "search_apollo_people",
            "search_people",
            description=(
                "Find people to contact by job title, seniority, place and employer. "
                "Free. Shows no emails and hides last names: enrich the people the "
                "user picks."
            ),
            tags=(PEOPLE, MAIN),
            input_schema={
                "titles": _p("array", "Job titles, any of them.", ["head of sales"]),
                "exact_titles": _p("boolean", "Leave out similar titles.", False),
                "seniorities": _p(
                    "array",
                    "owner, founder, c_suite, partner, vp, head, director, manager, "
                    "senior, entry, intern.",
                    ["director", "vp"],
                ),
                "locations": _p("array", "Where they live.", ["singapore"]),
                "company_locations": _p("array", "Company headquarters.", ["japan"]),
                **_COMPANY,
                "company_domains": _p("array", "Employers.", ["acme.com"]),
                "company_ids": _p(
                    "array", "Employers by Apollo id.", ["5e66b6381e05b4008c8331b8"]
                ),
                "keywords": _p("string", "Free words.", "fintech"),
                "name": _p("string", "The person's name.", "Ava Ruiz"),
                "email_status": _p(
                    "array",
                    "verified, unverified, likely to engage, unavailable.",
                    ["verified"],
                ),
                "exclude_titles": _p("array", "Titles to leave out.", ["assistant"]),
                **_PAGING,
            },
        ),
        client_op(
            "enrich_apollo_person",
            "enrich_person",
            description=(
                "Get a person's email, job, employer and, when asked, phone numbers. "
                "Costs 1 credit, plus 8 for a phone number. Give the id from a "
                "search, an email, a LinkedIn address, or a name with the company."
            ),
            tags=(PEOPLE, MAIN),
            parallelizable=False,
            input_schema={
                "person_id": _p(
                    "string",
                    "Id from search_apollo_people.",
                    "64a7ff0cc4dfae00013df1a5",
                ),
                "name": _p("string", "Full name.", "Ava Ruiz"),
                "company": _p("string", "Employer.", "Acme"),
                "domain": _p("string", "Employer's domain.", "acme.com"),
                "email": _p("string", "Email address.", "ava@acme.com"),
                "linkedin_url": _p(
                    "string", "LinkedIn profile.", "https://www.linkedin.com/in/avaruiz"
                ),
                **_REVEAL,
            },
        ),
        client_op(
            "enrich_apollo_people",
            "enrich_people",
            description="Enrich up to 100 people at once. Same credits per person.",
            tags=(PEOPLE,),
            parallelizable=False,
            input_schema={
                "people": _p(
                    "array",
                    "Each: {id}, {email}, {linkedin_url}, or {name, company or domain}.",
                    [{"id": "64a7ff0cc4dfae00013df1a5"}],
                    True,
                ),
                **_REVEAL,
            },
        ),
        client_op(
            "get_apollo_person",
            "get_person",
            description="Get everything Apollo knows about a person. Costs 1 credit.",
            tags=(PEOPLE,),
            parallelizable=False,
            input_schema={
                "person_id": _p(
                    "string", "Apollo person id.", "64a7ff0cc4dfae00013df1a5", True
                )
            },
        ),
        client_op(
            "get_apollo_enrichment",
            "get_enrichment",
            description=(
                "Get phone numbers, emails or checks that were not ready in time. Free."
            ),
            tags=(PEOPLE,),
            input_schema={
                "request_id": _p(
                    "string", "Id from request_ids.", "718432950164203887", True
                )
            },
        ),
        client_op(
            "validate_apollo_contact_data",
            "validate",
            description=(
                "Check whether up to 10 emails or phone numbers still work. Costs 1 "
                "credit per email, 8 or more per phone number."
            ),
            tags=(PEOPLE,),
            parallelizable=False,
            input_schema={
                "emails": _p("array", "Email addresses.", ["ava@acme.com"]),
                "phone_numbers": _p(
                    "array", "Phone numbers, instead of emails.", ["+14155550123"]
                ),
            },
        ),
    ]


def _companies() -> List[Operation]:
    company = _p("string", "Apollo company id.", "5e66b6381e05b4008c8331b8", True)
    return [
        client_op(
            "search_apollo_companies",
            "search_companies",
            description=(
                "Find companies by what they do, place, size, funding, growth and "
                "technology. Costs 1 credit per page."
            ),
            tags=(COMPANIES, MAIN),
            input_schema={
                "keywords": _p("array", "What they do.", ["payroll software"]),
                "locations": _p("array", "Headquarters.", ["malaysia"]),
                "name": _p("string", "Company name.", "Acme"),
                **_COMPANY,
                "funded_since": _p("string", "Funded on or after.", "2026-01-01"),
                "total_funding_min": _p("integer", "Funding in USD, from.", 5000000),
                "growth_min": _p(
                    "integer", "Head count growth in 12 months, percent, from.", 20
                ),
                "domains": _p("array", "Only these domains.", ["acme.com"]),
                "exclude_locations": _p("array", "Places to leave out.", ["ireland"]),
                **_PAGING,
            },
        ),
        client_op(
            "enrich_apollo_company",
            "enrich_company",
            description=(
                "Get a company's profile: business, size, revenue, funding, "
                "technologies. Costs 1 credit."
            ),
            tags=(COMPANIES, MAIN),
            parallelizable=False,
            input_schema={
                "domain": _p("string", "Domain. The surest way.", "acme.com"),
                "name": _p("string", "Name.", "Acme"),
                "linkedin_url": _p(
                    "string", "LinkedIn page.", "https://www.linkedin.com/company/acme"
                ),
            },
        ),
        client_op(
            "enrich_apollo_companies",
            "enrich_companies",
            description="Get the profiles of up to 100 companies. 1 credit each.",
            tags=(COMPANIES,),
            parallelizable=False,
            input_schema={
                "domains": _p("array", "Domains.", ["acme.com", "globex.com"], True)
            },
        ),
        client_op(
            "get_apollo_company",
            "get_company",
            description="Get a company's profile by its Apollo id. Costs 1 credit.",
            tags=(COMPANIES,),
            parallelizable=False,
            input_schema={"company_id": company},
        ),
        client_op(
            "list_apollo_job_postings",
            "list_job_postings",
            description="See which jobs a company advertises. Costs 1 credit per page.",
            tags=(COMPANIES,),
            input_schema={"company_id": company, **_PAGING},
        ),
        client_op(
            "search_apollo_news",
            "search_news",
            description="Find news about companies. Costs 1 credit per page.",
            tags=(COMPANIES,),
            input_schema={
                "company_ids": _p(
                    "array", "Apollo company ids.", ["5e66b6381e05b4008c8331b8"], True
                ),
                "categories": _p("array", "hires, investment, contract...", ["hires"]),
                "since": _p("string", "From this date.", "2026-11-01"),
                "until": _p("string", "Up to this date.", "2026-12-31"),
                **_PAGING,
            },
        ),
        client_op(
            "get_apollo_website_visits",
            "get_website_visits",
            description=(
                "See how often a company visited the user's website. Needs Apollo's "
                "website tracking."
            ),
            tags=(COMPANIES,),
            input_schema={
                "company_id": company,
                "website": _p(
                    "string", "The tracked site. Needed under 90 days.", "acme.dev"
                ),
                "start_date": _p("string", "Default 30 days ago.", "2026-12-01"),
                "end_date": _p("string", "Default today.", "2026-12-24"),
            },
        ),
    ]


def _contact_fields(new: bool) -> Dict[str, Dict[str, Any]]:
    return {
        "first_name": _p("string", "First name.", "Ava", new),
        "last_name": _p("string", "Last name.", "Ruiz", new),
        "email": _p("string", "Email address.", "ava@acme.com"),
        "title": _p("string", "Job title.", "VP Sales"),
        "company": _p("string", "Employer.", "Acme"),
        "website": _p("string", "Employer's website.", "https://acme.com"),
        "phone": _p("string", "Work phone.", "+14155550123"),
        "mobile": _p("string", "Mobile phone.", "+14155550124"),
        "location": _p("string", "Where they live.", "Austin, United States"),
        "stage": _p("string", "Contact stage name.", "New"),
        "saved_account": _SAVED,
        "custom_fields": _CUSTOM,
    }


def _contacts() -> List[Operation]:
    sort = _p(
        "string",
        "last_activity, last_opened, last_clicked, created or updated.",
        "last_activity",
    )
    return [
        client_op(
            "search_apollo_contacts",
            "search_contacts",
            description=(
                "Find the people saved in the team's Apollo, by words, stage or list."
            ),
            tags=(CONTACTS, MAIN),
            input_schema={
                "query": _p("string", "Name, title, employer or email.", "acme"),
                "stages": _p("array", "Contact stage names.", ["Interested"]),
                "lists": _p("array", "List names.", ["Q1 prospects"]),
                "sort": sort,
                "oldest_first": _p("boolean", "Turn the order round.", False),
                **_PAGING,
            },
        ),
        client_op(
            "get_apollo_contact",
            "get_contact",
            description="Get a saved contact with phones, sequences and custom fields.",
            tags=(CONTACTS,),
            input_schema={"contact": _CONTACT},
        ),
        client_op(
            "create_apollo_contact",
            "create_contact",
            description=(
                "Save a person as a contact. If the person is saved already, that "
                "contact is updated instead."
            ),
            tags=(CONTACTS, MAIN),
            parallelizable=False,
            input_schema={
                **_contact_fields(True),
                "lists": _p("array", "Lists to put them on.", ["Q1 prospects"]),
                "allow_duplicate": _p("boolean", "Always make a new contact.", False),
            },
        ),
        client_op(
            "create_apollo_contacts",
            "create_contacts",
            description=(
                "Save many people as contacts. People saved already stay unchanged "
                "and come back separately."
            ),
            tags=(CONTACTS,),
            parallelizable=False,
            input_schema={
                "contacts": _p(
                    "array",
                    "Each: first_name, last_name (or name), email, title, company, "
                    "phone, location, linkedin_url, stage, custom_fields.",
                    [{"name": "Ava Ruiz", "email": "ava@acme.com", "company": "Acme"}],
                    True,
                ),
                "lists": _p("array", "Lists to put them all on.", ["Q1 prospects"]),
                "owner": _OWNER,
            },
        ),
        client_op(
            "update_apollo_contact",
            "update_contact",
            description="Change a contact's details, stage or custom fields.",
            tags=(CONTACTS, MAIN),
            parallelizable=False,
            input_schema={"contact": _CONTACT, **_contact_fields(False)},
        ),
        client_op(
            "update_apollo_contacts",
            "update_contacts",
            description="Change the stage, owner or a field of many contacts at once.",
            tags=(CONTACTS,),
            parallelizable=False,
            input_schema={
                "contacts": _CONTACT_LIST,
                "stage": _p("string", "Contact stage name.", "Interested"),
                "owner": _OWNER,
                "company": _p("string", "Employer for all of them.", "Acme"),
                "title": _p("string", "Job title for all of them.", "Account manager"),
                "custom_fields": _CUSTOM,
            },
        ),
        client_op(
            "list_apollo_stages",
            "list_stages",
            description="List the stages for contacts, accounts or deals.",
            tags=(CONTACTS, ACCOUNTS, DEALS, MAIN),
            input_schema={
                "kind": _p("string", "contact (default), account or deal.", "deal")
            },
        ),
        client_op(
            "list_apollo_notes",
            "list_notes",
            description="Read the notes on a contact, a saved account or a deal.",
            tags=(CONTACTS,),
            input_schema={
                "contact": {**_CONTACT, "required": False},
                "saved_account": _SAVED,
                "deal_id": _p("string", "Deal id.", _ID),
                "since": _p("string", "From this date.", "2026-11-01"),
                "limit": _p("integer", "Results (default 25, max 100).", 25),
                "skip": _p("integer", "Notes to skip.", 0),
            },
        ),
        client_op(
            "find_apollo_duplicate",
            "find_duplicate",
            description="Check whether a contact is saved twice.",
            tags=(CONTACTS,),
            input_schema={"contact": _CONTACT},
        ),
        client_op(
            "merge_apollo_contacts",
            "merge_contacts",
            description=(
                "Merge duplicate contacts into one. The others disappear and cannot "
                "be split again."
            ),
            tags=(CONTACTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "keep": _p("string", "Contact that stays: id or email.", _ID, True),
                "duplicates": _p(
                    "array",
                    "Contacts to merge into it (max 10).",
                    ["66e34b81740c50074e3d1bd5"],
                    True,
                ),
            },
        ),
    ]


def _accounts() -> List[Operation]:
    saved = {**_SAVED, "required": True}
    fields = {
        "domain": _p("string", "Domain.", "acme.com"),
        "phone": _p("string", "Phone.", "+14155550123"),
        "location": _p("string", "Place.", "Austin, United States"),
        "stage": _p("string", "Account stage name.", "Active Opportunity"),
        "owner": _OWNER,
        "custom_fields": _CUSTOM,
    }
    return [
        client_op(
            "search_apollo_accounts",
            "search_accounts",
            description="Find the companies saved in the team's Apollo.",
            tags=(ACCOUNTS, MAIN),
            input_schema={
                "query": _p("string", "Company name.", "acme"),
                "stages": _p("array", "Account stage names.", ["Cold"]),
                "lists": _p("array", "List names.", ["Target accounts"]),
                "sort": _p(
                    "string", "last_activity, created or updated.", "last_activity"
                ),
                "oldest_first": _p("boolean", "Turn the order round.", False),
                **_PAGING,
            },
        ),
        client_op(
            "get_apollo_account",
            "get_account",
            description="Get a saved company with owner, stage and custom fields.",
            tags=(ACCOUNTS,),
            input_schema={"saved_account": saved},
        ),
        client_op(
            "create_apollo_account",
            "create_account",
            description="Save a company. Search first: Apollo does not check for doubles.",
            tags=(ACCOUNTS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Company name.", "Acme", True),
                **fields,
            },
        ),
        client_op(
            "create_apollo_accounts",
            "create_accounts",
            description=(
                "Save many companies. Those saved already stay unchanged and come "
                "back separately."
            ),
            tags=(ACCOUNTS,),
            parallelizable=False,
            input_schema={
                "accounts": _p(
                    "array",
                    "Each: name, domain, phone, location, stage, owner, linkedin_url, "
                    "company_id, custom_fields.",
                    [{"name": "Acme", "domain": "acme.com"}],
                    True,
                ),
                "lists": _p("array", "Lists to put them all on.", ["Target accounts"]),
            },
        ),
        client_op(
            "update_apollo_account",
            "update_account",
            description="Change a saved company.",
            tags=(ACCOUNTS,),
            parallelizable=False,
            input_schema={
                "saved_account": saved,
                "name": _p("string", "New name.", "Acme Ltd"),
                **fields,
            },
        ),
        client_op(
            "update_apollo_accounts",
            "update_accounts",
            description="Change the stage or owner of many saved companies at once.",
            tags=(ACCOUNTS,),
            parallelizable=False,
            input_schema={
                "account_ids": _p(
                    "array", "Saved accounts: ids, names or domains.", [_ID], True
                ),
                "stage": fields["stage"],
                "owner": _OWNER,
            },
        ),
    ]


def _deals() -> List[Operation]:
    deal = _p("string", "Deal id.", _ID, True)
    fields = {
        "amount": _p("number", "Value.", 12000),
        "stage": _p("string", "Deal stage name.", "Qualify"),
        "close_date": _p("string", "Expected close date.", "2027-01-31"),
        "owner": _OWNER,
        "custom_fields": _CUSTOM,
    }
    return [
        client_op(
            "search_apollo_deals",
            "search_deals",
            description="Find deals by words, stage, owner, value or date.",
            tags=(DEALS, MAIN),
            input_schema={
                "query": _p("string", "Deal or company name.", "acme"),
                "stages": _p("array", "Deal stage names.", ["Negotiation"]),
                "owner": _OWNER,
                "saved_account": _SAVED,
                "state": _p("string", "open or closed.", "open"),
                "amount_min": _p("number", "Value from.", 5000),
                "amount_max": _p("number", "Value to.", 50000),
                "close_from": _p("string", "Closes on or after.", "2027-01-01"),
                "close_to": _p("string", "Closes on or before.", "2027-03-31"),
                "not_updated_since": _p(
                    "string", "Untouched since this date: stale deals.", "2026-11-01"
                ),
                "sort": _p("string", "amount, close_date, created, updated.", "amount"),
                "smallest_first": _p("boolean", "Turn the order round.", False),
                **_PAGING,
            },
        ),
        client_op(
            "get_apollo_deal",
            "get_deal",
            description="Get a deal with its next step, reasons and custom fields.",
            tags=(DEALS,),
            input_schema={"deal_id": deal},
        ),
        client_op(
            "create_apollo_deal",
            "create_deal",
            description="Create a deal.",
            tags=(DEALS, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Acme: team plan", True),
                "saved_account": _SAVED,
                **fields,
            },
        ),
        client_op(
            "update_apollo_deal",
            "update_deal",
            description="Move a deal to another stage or change its details.",
            tags=(DEALS, MAIN),
            parallelizable=False,
            input_schema={
                "deal_id": deal,
                "name": _p("string", "New name.", "Acme: company plan"),
                **fields,
            },
        ),
        client_op(
            "list_apollo_contact_deals",
            "list_contact_deals",
            description="List the deals a contact is part of.",
            tags=(DEALS,),
            input_schema={"contact": _CONTACT},
        ),
    ]


def _lists() -> List[Operation]:
    kind = _p("string", "contacts (default) or accounts.", "contacts")
    records = _p("array", "Contact ids or emails, or saved account ids.", [_ID], True)
    return [
        client_op(
            "list_apollo_lists",
            "list_lists",
            description="List the team's lists with how many records each holds.",
            tags=(LISTS, MAIN),
            input_schema={
                "kind": _p("string", "Only contacts or accounts.", "contacts")
            },
        ),
        client_op(
            "create_apollo_list",
            "create_list",
            description="Create an empty list.",
            tags=(LISTS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Q1 prospects", True),
                "kind": kind,
            },
        ),
        client_op(
            "rename_apollo_list",
            "rename_list",
            description="Rename a list.",
            tags=(LISTS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name now.", "Q1 prospects", True),
                "new_name": _p("string", "New name.", "Q1 warm leads", True),
                "kind": kind,
            },
        ),
        client_op(
            "add_to_apollo_list",
            "add_to_list",
            description="Put records on lists. A list that does not exist is created.",
            tags=(LISTS, MAIN),
            parallelizable=False,
            input_schema={
                "lists": _p("array", "List names.", ["Q1 prospects"], True),
                "records": records,
                "kind": kind,
            },
        ),
        client_op(
            "remove_from_apollo_list",
            "remove_from_list",
            description="Take records off lists. The records themselves stay.",
            tags=(LISTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "lists": _p("array", "List names.", ["Q1 prospects"], True),
                "records": records,
                "kind": kind,
            },
        ),
    ]


def _sequences() -> List[Operation]:
    sequence = _p("string", "Sequence name or id.", "Founders outreach", True)
    schedule = _p("string", "Sending schedule name.", "Normal Business Hours")
    most = _p("integer", "Most emails per day.", 50)
    return [
        client_op(
            "search_apollo_sequences",
            "search_sequences",
            description=(
                "List outreach sequences with how many people got, opened and "
                "answered the emails."
            ),
            tags=(SEQUENCES, MAIN),
            input_schema={
                "query": _p("string", "Words in the name.", "founders"),
                **_PAGING,
            },
        ),
        client_op(
            "create_apollo_sequence",
            "create_sequence",
            description=(
                "Create a sequence of emails, calls and LinkedIn steps. It stays off "
                "until it is activated."
            ),
            tags=(SEQUENCES, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Founders outreach", True),
                "steps": _p(
                    "array",
                    "In order: {type, subject, body, note, wait_days, wait_minutes, "
                    "priority}. type: email (default, sent by Apollo), manual_email, "
                    "call, todo, linkedin_connect, linkedin_message, linkedin_view, "
                    "linkedin_interact. An email without a subject answers the one "
                    "before. Text may use {{first_name}} and {{company}}. Default "
                    "wait: 3 days.",
                    [
                        {
                            "subject": "Quick question, {{first_name}}",
                            "body": "Hi {{first_name}},\n\nHow does {{company}} do it?",
                        },
                        {"body": "Any thoughts?", "wait_days": 3},
                        {"type": "call", "note": "Ask about their team."},
                    ],
                    True,
                ),
                "schedule": schedule,
                "max_emails_per_day": most,
                "finish_on_reply": _p(
                    "boolean", "Stop for a person who answers (default true).", True
                ),
                "lists": _p("array", "Labels for the sequence.", ["Q1"]),
                "activate": _p("boolean", "Turn it on right away.", False),
            },
        ),
        client_op(
            "update_apollo_sequence",
            "update_sequence",
            description=(
                "Change a sequence's name, schedule, owner or limits. Steps cannot be "
                "changed here: create a new sequence instead."
            ),
            tags=(SEQUENCES,),
            parallelizable=False,
            input_schema={
                "sequence": sequence,
                "name": _p("string", "New name.", "Founders outreach 2"),
                "schedule": schedule,
                "max_emails_per_day": most,
                "owner": _OWNER,
                "cc": _p("array", "Addresses to copy on every email.", ["b@acme.dev"]),
                "bcc": _p("array", "Addresses to copy unseen.", ["crm@acme.dev"]),
            },
        ),
        client_op(
            "add_to_apollo_sequence",
            "add_to_sequence",
            description=(
                "Put contacts on a sequence. On an active sequence Apollo starts to "
                "email them. The answer names who was skipped and why."
            ),
            tags=(SEQUENCES, MAIN),
            parallelizable=False,
            input_schema={
                "sequence": sequence,
                "contacts": {**_CONTACT_LIST, "required": False},
                "lists": _p("array", "Everyone on these lists.", ["Q1 prospects"]),
                "mailboxes": _p(
                    "array",
                    "Addresses to send from (default: the user's own).",
                    ["ann@acme.dev"],
                ),
                "start_at": _p("string", "Wait until then.", "2027-01-04"),
                "allow_unverified_email": _p(
                    "boolean", "Include unverified emails. They bounce more.", False
                ),
                "allow_no_email": _p("boolean", "Include people without email.", False),
                "allow_in_other_sequences": _p(
                    "boolean", "Include people who are or were in another one.", False
                ),
                "allow_same_company": _p(
                    "boolean", "Include colleagues of people in it.", False
                ),
                "allow_job_change": _p(
                    "boolean", "Include people who changed jobs.", False
                ),
            },
        ),
        client_op(
            "stop_apollo_sequence_contacts",
            "stop_sequence_contacts",
            description="Stop a sequence for certain contacts.",
            tags=(SEQUENCES, MAIN),
            parallelizable=False,
            input_schema={
                "sequences": _p(
                    "array", "Sequence names or ids.", ["Founders outreach"], True
                ),
                "contacts": _CONTACT_LIST,
                "how": _p(
                    "string",
                    "finished (default), stop, or remove (as if never added).",
                    "finished",
                ),
            },
        ),
        client_op(
            "activate_apollo_sequence",
            "activate_sequence",
            description="Turn a sequence on. Apollo starts to send its emails.",
            tags=(SEQUENCES,),
            parallelizable=False,
            input_schema={"sequence": sequence},
        ),
        client_op(
            "pause_apollo_sequence",
            "pause_sequence",
            description="Turn a sequence off. Nothing more is sent until it is on.",
            tags=(SEQUENCES,),
            parallelizable=False,
            input_schema={"sequence": sequence},
        ),
        client_op(
            "archive_apollo_sequence",
            "archive_sequence",
            description="Archive a sequence. Everyone in it is finished.",
            tags=(SEQUENCES,),
            parallelizable=False,
            destructive=True,
            input_schema={"sequence": sequence},
        ),
        client_op(
            "list_apollo_sequence_activity",
            "list_sequence_activity",
            description="See what happened to a contact in sequences.",
            tags=(SEQUENCES,),
            input_schema={
                "contact": _CONTACT,
                "sequence": {**sequence, "required": False},
                "limit": _p("integer", "Events (default 50, max 50).", 50),
            },
        ),
        client_op(
            "list_apollo_schedules",
            "list_schedules",
            description="List the sending schedules sequences can use.",
            tags=(SEQUENCES,),
            input_schema={},
        ),
    ]


def _emails() -> List[Operation]:
    letter = {
        "contact": {**_CONTACT, "required": False},
        "subject": _p("string", "Subject.", "Quick question"),
        "body": _p("string", "Text or HTML.", "Hi Ava,\n\nHow are you?"),
        "cc": _p("array", "Copies.", ["ben@acme.com"]),
        "bcc": _p("array", "Hidden copies.", ["crm@acme.dev"]),
        "reply_to_email_id": _p("string", "Answer this Apollo email.", _ID),
        "track_opens": _p("boolean", "Track opens and clicks.", True),
    }
    return [
        client_op(
            "send_apollo_email",
            "send_email",
            description=(
                "Send one email to a saved contact from the user's mailbox, or send a "
                "draft. Waits for the result."
            ),
            tags=(EMAILS, MAIN),
            parallelizable=False,
            input_schema={
                **letter,
                "draft_id": _p("string", "Send this draft instead.", _ID),
            },
        ),
        client_op(
            "draft_apollo_email",
            "draft_email",
            description="Write an email to a contact without sending it.",
            tags=(EMAILS,),
            parallelizable=False,
            input_schema=letter,
        ),
        client_op(
            "search_apollo_emails",
            "search_emails",
            description=(
                "Find outreach emails: who opened, answered or bounced, by sequence "
                "and date."
            ),
            tags=(EMAILS, MAIN),
            input_schema={
                "query": _p("string", "Words.", "pricing"),
                "status": _p(
                    "array",
                    "delivered, scheduled, drafted, not_opened, opened, clicked, "
                    "unsubscribed, demoed, bounced, spam_blocked, failed_other.",
                    ["opened"],
                ),
                "reply": _p(
                    "array",
                    "willing_to_meet, follow_up_question, person_referral, "
                    "out_of_office, already_left_company_or_not_right_person, "
                    "not_interested, unsubscribe, none_of_the_above.",
                    ["willing_to_meet"],
                ),
                "sequences": _p("array", "Sequence names.", ["Founders outreach"]),
                "users": _p("array", "Senders: emails or me.", ["me"]),
                "start_date": _p("string", "Sent on or after.", "2026-12-01"),
                "end_date": _p("string", "Sent on or before.", "2026-12-31"),
                **_PAGING,
            },
        ),
        client_op(
            "get_apollo_emails",
            "get_emails",
            description="Read the full text of sent emails.",
            tags=(EMAILS,),
            input_schema={"email_ids": _p("array", "Email ids.", [_ID], True)},
        ),
        client_op(
            "get_apollo_email_activity",
            "get_email_activity",
            description="See the opens, clicks and answer of one email.",
            tags=(EMAILS,),
            input_schema={"email_id": _p("string", "Email id.", _ID, True)},
        ),
        client_op(
            "list_apollo_mailboxes",
            "list_mailboxes",
            description="List the mailboxes Apollo can send from.",
            tags=(EMAILS, SEQUENCES),
            input_schema={},
        ),
    ]


def _tasks() -> List[Operation]:
    kinds = (
        "call, email, todo, linkedin_connect, linkedin_message, linkedin_view or "
        "linkedin_interact."
    )
    task = _p("string", "Task id.", _ID, True)
    note = _p("string", "What to do.", "Ask about the demo")
    title = _p("string", "Title.", "Follow up with Ava")
    priority = _p("string", "high, medium or low.", "high")
    return [
        client_op(
            "search_apollo_tasks",
            "search_tasks",
            description="List the team's tasks.",
            tags=(TASKS, MAIN),
            input_schema={
                "sort": _p("string", "due (latest first) or priority.", "due"),
                **_PAGING,
            },
        ),
        client_op(
            "create_apollo_tasks",
            "create_tasks",
            description="Plan a call, an email or another to-do for contacts.",
            tags=(TASKS, MAIN),
            parallelizable=False,
            input_schema={
                "contacts": _CONTACT_LIST,
                "type": _p("string", kinds, "call", True),
                "due": _p(
                    "string", "Date or time (ISO 8601).", "2027-01-05T10:00:00Z", True
                ),
                "title": title,
                "note": note,
                "priority": priority,
                "owner": {**_OWNER, "description": "Who does it (default: the user)."},
            },
        ),
        client_op(
            "get_apollo_task",
            "get_task",
            description="Get one task.",
            tags=(TASKS,),
            input_schema={"task_id": task},
        ),
        client_op(
            "update_apollo_task",
            "update_task",
            description="Change an open task.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "task_id": task,
                "due": _p("string", "Date or time.", "2027-01-06"),
                "title": title,
                "note": note,
                "priority": priority,
                "type": _p("string", kinds, "email"),
                "owner": _OWNER,
            },
        ),
        client_op(
            "complete_apollo_task",
            "complete_task",
            description="Mark a task as done, or skip it.",
            tags=(TASKS,),
            parallelizable=False,
            input_schema={
                "task_id": task,
                "note": _p("string", "What came of it.", "Left a voicemail"),
                "skip": _p("boolean", "Skip it instead.", False),
            },
        ),
    ]


def _calls() -> List[Operation]:
    dates = {
        "start_date": _p("string", "On or after.", "2026-12-01"),
        "end_date": _p("string", "On or before.", "2026-12-31"),
    }
    status = _p("string", "completed, no_answer, busy or failed.", "completed")
    seconds = _p("integer", "Length in seconds.", 320)
    note = _p("string", "What was said.", "Wants a demo in January")
    return [
        client_op(
            "search_apollo_calls",
            "search_calls",
            description="List phone calls with notes and recordings.",
            tags=(CALLS,),
            input_schema={
                "query": _p("string", "Words.", "acme"),
                **dates,
                "direction": _p("string", "incoming or outgoing.", "outgoing"),
                "min_seconds": _p("integer", "At least this long.", 60),
                "users": _p("array", "Team members: emails or me.", ["me"]),
                **_PAGING,
            },
        ),
        client_op(
            "log_apollo_call",
            "log_call",
            description="Record a phone call that was made outside Apollo.",
            tags=(CALLS,),
            parallelizable=False,
            input_schema={
                "contact": _CONTACT,
                "start_time": _p(
                    "string", "When (ISO 8601).", "2026-12-20T09:30:00Z", True
                ),
                "status": status,
                "seconds": seconds,
                "note": note,
                "to_number": _p("string", "Number called.", "+14155550123"),
                "from_number": _p("string", "Number it came from.", "+14155550100"),
                "caller": {**_OWNER, "description": "Who called (default: the user)."},
            },
        ),
        client_op(
            "update_apollo_call",
            "update_call",
            description="Correct a logged call or add a note to it.",
            tags=(CALLS,),
            parallelizable=False,
            input_schema={
                "call_id": _p("string", "Call id.", _ID, True),
                "note": note,
                "status": status,
                "start_time": _p("string", "When.", "2026-12-20T09:30:00Z"),
                "seconds": seconds,
            },
        ),
        client_op(
            "search_apollo_conversations",
            "search_conversations",
            description="Find recorded meetings and calls.",
            tags=(CALLS,),
            input_schema={
                "contact": {**_CONTACT, "required": False},
                "saved_account": _SAVED,
                "kind": _p("string", "meeting or call.", "meeting"),
                **dates,
                **_PAGING,
            },
        ),
        client_op(
            "get_apollo_conversation",
            "get_conversation",
            description="Read a recorded meeting: summary, next steps, transcript.",
            tags=(CALLS,),
            input_schema={
                "conversation_id": _p("string", "Conversation id.", _ID, True),
                "with_transcript": _p(
                    "boolean", "Include the transcript (default true).", True
                ),
            },
        ),
    ]


def _team() -> List[Operation]:
    kind = "contact, account or deal."
    return [
        client_op(
            "get_apollo_usage",
            "get_usage",
            description="See how many credits are left.",
            tags=(TEAM, MAIN),
            input_schema={
                "rate_limits": _p("boolean", "Also show request limits.", False)
            },
        ),
        client_op(
            "run_apollo_report",
            "run_report",
            description=(
                "Measure outreach and sales: emails, replies, calls, meetings, tasks, "
                "deals, by person, sequence, stage or time. The guidance names the "
                "metrics."
            ),
            tags=(TEAM, MAIN),
            input_schema={
                "metrics": _p(
                    "array",
                    "Metric names.",
                    ["num_emails_sent", "percent_emails_replied"],
                    True,
                ),
                "by": _p(
                    "string",
                    "user, team, day, week, month, weekday, hour, sequence, step, "
                    "mailbox, contact_stage, title, seniority, country, account, "
                    "industry, company_size, deal_stage, deal_owner, call_outcome, "
                    "task_type...",
                    "user",
                ),
                "split_by": _p("string", "A second one of these.", "week"),
                "period": _p(
                    "string",
                    "today, yesterday, last_7_days, last_30_days (default), "
                    "last_3_months, last_12_months, current_week, current_month, "
                    "current_quarter, previous_month, all_time...",
                    "last_30_days",
                ),
                "start_date": _p("string", "Own period, from.", "2026-10-01"),
                "end_date": _p("string", "Own period, to.", "2026-12-31"),
                "users": _p("array", "Only these people: emails or me.", ["me"]),
                "sequences": _p("array", "Only these.", ["Founders outreach"]),
                "sort_by": _p(
                    "string", "Metric to sort by, high to low.", "num_emails_sent"
                ),
                "limit": _p("integer", "Rows (default 50).", 50),
            },
        ),
        client_op(
            "list_apollo_users",
            "list_users",
            description="List the people in the team's Apollo.",
            tags=(TEAM,),
            input_schema={},
        ),
        client_op(
            "list_apollo_fields",
            "list_fields",
            description="List custom fields with their choices.",
            tags=(TEAM,),
            input_schema={
                "kind": _p("string", f"Only for {kind}", "contact"),
                "include_system": _p("boolean", "Also Apollo's own fields.", False),
            },
        ),
        client_op(
            "create_apollo_field",
            "create_field",
            description="Create a custom field.",
            tags=(TEAM,),
            parallelizable=False,
            input_schema={
                "label": _p("string", "Name.", "Plan", True),
                "kind": _p("string", kind, "contact", True),
                "type": _p(
                    "string",
                    "string (default), textarea, number, date, datetime or boolean.",
                    "string",
                ),
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_people(),
        *_companies(),
        *_contacts(),
        *_accounts(),
        *_deals(),
        *_lists(),
        *_sequences(),
        *_emails(),
        *_tasks(),
        *_calls(),
        *_team(),
    ]
