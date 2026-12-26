"""What the Apollo client sends and returns: names, shapes, wording.

Apollo's records carry a hundred fields each. The ``lean_*`` functions keep
what an agent reads or passes on.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

ID = re.compile(r"^[0-9a-f]{24}$")


def clean(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Drop what the caller did not set; Apollo treats empty values as "clear"."""
    return {k: v for k, v in payload.items() if v is not None and v != "" and v != []}


def compact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {k: compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v not in (None, "", {}, [])}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


def pick(source: Dict[str, Any], *keys: str) -> Dict[str, Any]:
    return compact({k: source.get(k) for k in keys})


def listed(value: Any) -> List[Any]:
    """One value or a list of them, as a list."""
    if value is None or value == "":
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def domain_of(value: Any) -> str:
    """``https://www.acme.com/about`` or ``ann@acme.com`` as ``acme.com``."""
    text = str(value or "").strip().lower()
    text = text.split("://", 1)[-1].split("/", 1)[0].rsplit("@", 1)[-1]
    return text[4:] if text.startswith("www.") else text


def head_count(value: Any) -> str:
    """``11-50``, ``11,50`` or ``1000+`` in Apollo's "from,to" form."""
    text = re.sub(r"\s", "", str(value))
    if text.endswith("+"):
        return f"{text[:-1].replace(',', '')},10000000"
    return ",".join(p for p in re.split(r"[-,]", text) if p)


def technology(value: Any) -> str:
    return re.sub(r"[ .]", "_", str(value).strip().lower())


def moment(value: Any) -> Optional[str]:
    """A date or time as Apollo takes it; a bare date means 09:00 UTC."""
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return f"{text}T09:00:00Z"
    return text or None


def to_html(text: Optional[str]) -> Optional[str]:
    """Plain text as simple HTML; text that has tags already is kept."""
    if not text or re.search(r"</?[a-zA-Z][^>]*>", text):
        return text
    blocks = re.split(r"\n\s*\n", html.escape(text.strip(), quote=False))
    return "".join(f"<p>{b.strip().replace(chr(10), '<br>')}</p>" for b in blocks)


def place(source: Dict[str, Any]) -> Optional[str]:
    parts = [source.get(k) for k in ("city", "state", "country")]
    return ", ".join(p for p in parts if p) or source.get("present_raw_address")


# ── records ─────────────────────────────────────────────────────────────


def lean_company(company: Any, full: bool = False) -> Dict[str, Any]:
    if not isinstance(company, dict):
        return {}
    phone = company.get("primary_phone") or {}
    out = {
        "id": company.get("id"),
        "name": company.get("name"),
        "domain": company.get("primary_domain") or company.get("domain"),
        "website": company.get("website_url"),
        "linkedin_url": company.get("linkedin_url"),
        "phone": company.get("sanitized_phone")
        or company.get("phone")
        or phone.get("number"),
        "industry": company.get("industry"),
        "employees": company.get("estimated_num_employees"),
        "revenue": company.get("annual_revenue_printed")
        or company.get("organization_revenue_printed"),
        "founded_year": company.get("founded_year"),
        "location": place(company),
        "saved_as_account": company.get("account_id"),
    }
    growth = company.get("organization_headcount_twelve_month_growth")
    if growth is not None:
        out["headcount_growth_12_months_percent"] = growth
    if full:
        out.update(
            description=company.get("short_description")
            or company.get("seo_description"),
            address=company.get("raw_address"),
            stock_symbol=company.get("publicly_traded_symbol"),
            total_funding=company.get("total_funding_printed"),
            latest_funding_stage=company.get("latest_funding_stage"),
            latest_funding_date=str(company.get("latest_funding_round_date") or "")[
                :10
            ],
            funding_rounds=[
                pick(e, "date", "type", "investors", "amount", "currency")
                for e in listed(company.get("funding_events"))[:8]
                if isinstance(e, dict)
            ],
            keywords=listed(company.get("keywords"))[:20],
            technologies=listed(company.get("technology_names"))[:60],
            employees_by_department={
                k: v
                for k, v in (company.get("departmental_head_count") or {}).items()
                if v
            },
            subsidiaries=company.get("num_suborganizations") or None,
            owned_by=(company.get("owned_by_organization") or {}).get("name"),
        )
    return compact(out)


def lean_found_person(person: Dict[str, Any]) -> Dict[str, Any]:
    """A search result: the last name is hidden until the person is enriched."""
    last = person.get("last_name") or person.get("last_name_obfuscated") or ""
    company = person.get("organization") or {}
    return compact(
        {
            "id": person.get("id"),
            "name": f"{person.get('first_name') or ''} {last}".strip(),
            "title": person.get("title"),
            "company": company.get("name"),
            "has_email": person.get("has_email"),
            "has_direct_phone": person.get("has_direct_phone"),
            "updated": str(person.get("last_refreshed_at") or "")[:10],
        }
    )


def lean_phone(number: Dict[str, Any]) -> Dict[str, Any]:
    dnc = number.get("dnc_status_cd")
    return compact(
        {
            "number": number.get("sanitized_number") or number.get("raw_number"),
            "type": number.get("type_cd") or number.get("type"),
            "status": number.get("status_cd") or number.get("status"),
            "confidence": number.get("confidence_cd"),
            "do_not_call_status": None if dnc == "not_found" else dnc,
        }
    )


def lean_person(person: Any) -> Dict[str, Any]:
    if not isinstance(person, dict):
        return {}
    jobs = [
        compact(
            {
                "title": j.get("title"),
                "company": j.get("organization_name"),
                "from": j.get("start_date"),
                "to": None if j.get("current") else j.get("end_date"),
                "current": j.get("current") or None,
            }
        )
        for j in listed(person.get("employment_history"))[:8]
        if isinstance(j, dict)
    ]
    contact = person.get("contact") or {}
    return compact(
        {
            "id": person.get("id"),
            "name": person.get("name"),
            "title": person.get("title"),
            "headline": person.get("headline"),
            "email": person.get("email"),
            "email_status": person.get("email_status"),
            "personal_emails": person.get("personal_emails"),
            "phone_numbers": [
                lean_phone(n)
                for n in listed(
                    person.get("phone_numbers") or contact.get("phone_numbers")
                )
            ],
            "linkedin_url": person.get("linkedin_url"),
            "location": place(person),
            "seniority": person.get("seniority"),
            "departments": person.get("departments"),
            "match_confidence": person.get("match_confidence"),
            "company": lean_company(person.get("organization")),
            "jobs": jobs,
            "saved_as_contact": person.get("contact_id") or contact.get("id"),
        }
    )


def lean_contact(
    contact: Dict[str, Any], stages: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    stage = contact.get("contact_stage_id")
    return compact(
        {
            "id": contact.get("id"),
            "name": contact.get("name"),
            "title": contact.get("title"),
            "email": contact.get("email"),
            "email_status": contact.get("email_status"),
            "unsubscribed": contact.get("email_unsubscribed") or None,
            "phone": contact.get("sanitized_phone"),
            "phone_numbers": [
                lean_phone(n) for n in listed(contact.get("phone_numbers"))
            ],
            "company": contact.get("organization_name"),
            "account_id": contact.get("account_id"),
            "stage": (stages or {}).get(stage, stage),
            "owner_id": contact.get("owner_id"),
            "location": place(contact),
            "linkedin_url": contact.get("linkedin_url"),
            "list_ids": contact.get("label_ids"),
            "sequences": [
                pick(s, "emailer_campaign_id", "status", "inactive_reason", "added_at")
                for s in listed(contact.get("contact_campaign_statuses"))
            ],
            "custom_fields": contact.get("typed_custom_fields"),
            "last_activity": contact.get("last_activity_date"),
            "created_at": contact.get("created_at"),
        }
    )


def lean_account(
    account: Dict[str, Any], stages: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    stage = account.get("account_stage_id")
    return compact(
        {
            "id": account.get("id"),
            "name": account.get("name"),
            "domain": account.get("domain") or account.get("primary_domain"),
            "phone": account.get("sanitized_phone") or account.get("phone"),
            "location": account.get("raw_address") or place(account),
            "stage": (stages or {}).get(stage, stage),
            "owner_id": account.get("owner_id"),
            "contacts": account.get("num_contacts"),
            "company_id": account.get("organization_id"),
            "industry": account.get("industry"),
            "employees": account.get("estimated_num_employees"),
            "linkedin_url": account.get("linkedin_url"),
            "list_ids": account.get("label_ids"),
            "custom_fields": account.get("typed_custom_fields"),
            "last_activity": account.get("last_activity_date"),
            "created_at": account.get("created_at"),
        }
    )


def lean_deal(
    deal: Dict[str, Any], stages: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    stage = deal.get("opportunity_stage_id")
    account = deal.get("account") or {}
    state = "won" if deal.get("is_won") else "lost" if deal.get("is_closed") else "open"
    return compact(
        {
            "id": deal.get("id"),
            "name": deal.get("name"),
            "amount": deal.get("amount"),
            "stage": deal.get("stage_name") or (stages or {}).get(stage, stage),
            "state": state,
            "close_date": str(deal.get("closed_date") or "")[:10],
            "account_id": deal.get("account_id"),
            "account": account.get("name"),
            "owner_id": deal.get("owner_id"),
            "next_step": deal.get("next_step"),
            "next_step_date": deal.get("next_step_date"),
            "description": deal.get("description"),
            "lost_reason": deal.get("closed_lost_reason"),
            "won_reason": deal.get("closed_won_reason"),
            "custom_fields": deal.get("typed_custom_fields"),
            "last_activity": deal.get("last_activity_date"),
            "created_at": deal.get("created_at"),
        }
    )


_COUNTS = (
    "scheduled",
    "delivered",
    "opened",
    "clicked",
    "replied",
    "demoed",
    "bounced",
    "unsubscribed",
)


def lean_sequence(sequence: Dict[str, Any]) -> Dict[str, Any]:
    """Counts arrive as "loading" while Apollo works them out."""
    return compact(
        {
            "id": sequence.get("id"),
            "name": sequence.get("name"),
            "active": sequence.get("active"),
            "archived": sequence.get("archived") or None,
            "steps": sequence.get("num_steps"),
            "people": {
                name: sequence[f"unique_{name}"]
                for name in _COUNTS
                if isinstance(sequence.get(f"unique_{name}"), (int, float))
            },
            "schedule_id": sequence.get("emailer_schedule_id"),
            "max_emails_per_day": sequence.get("max_emails_per_day"),
            "owner_id": sequence.get("user_id"),
            "last_used_at": sequence.get("last_used_at"),
            "created_at": sequence.get("created_at"),
        }
    )


def lean_step(step: Dict[str, Any]) -> Dict[str, Any]:
    return pick(step, "id", "position", "type", "wait_time", "wait_mode", "note")


def lean_email(message: Dict[str, Any], body: bool = False) -> Dict[str, Any]:
    out = {
        "id": message.get("id"),
        "status": message.get("status"),
        "subject": message.get("subject"),
        "from": message.get("from_email")
        or (message.get("send_from") or {}).get("email"),
        "to": message.get("to_email")
        or [
            r.get("email")
            for r in listed(message.get("recipients"))
            if (r.get("recipient_type_cd") or r.get("type")) == "to"
        ],
        "to_name": message.get("to_name"),
        "due_at": None if message.get("completed_at") else message.get("due_at"),
        "sent_at": message.get("completed_at") or message.get("sent_at"),
        "replied": message.get("replied"),
        "reply_class": message.get("reply_class"),
        "bounced": message.get("bounce") or None,
        "sequence": message.get("campaign_name"),
        "sequence_id": message.get("emailer_campaign_id"),
        "contact_id": message.get("contact_id"),
    }
    if message.get("status") == "failed":
        out["not_sent_reason"] = message.get("not_sent_reason")
        out["failure_reason"] = message.get("failure_reason")
    if body:
        out["body"] = message.get("body") or message.get("body_text")
    return compact(out)


def lean_task(task: Dict[str, Any]) -> Dict[str, Any]:
    contact = task.get("contact") or {}
    kind = str(task.get("type") or "")
    return compact(
        {
            "id": task.get("id"),
            "type": next((k for k, v in TASK_TYPES.items() if v == kind), kind),
            "title": task.get("title"),
            "note": task.get("note"),
            "status": task.get("status"),
            "priority": task.get("priority"),
            "due_at": task.get("due_at"),
            "contact_id": task.get("contact_id"),
            "contact": contact.get("name"),
            "company": contact.get("organization_name"),
            "owner_id": task.get("user_id"),
            "sequence_id": task.get("emailer_campaign_id"),
            "deal_id": task.get("opportunity_id"),
            "completed_at": task.get("completed_at"),
        }
    )


def lean_call(call: Dict[str, Any]) -> Dict[str, Any]:
    contact = call.get("contact") or {}
    try:
        start, end = (
            datetime.fromisoformat(str(call[k]).replace("Z", "+00:00"))
            for k in ("start_time", "end_time")
        )
        seconds = int((end - start).total_seconds())
    except (KeyError, ValueError):
        seconds = call.get("duration")
    return compact(
        {
            "id": call.get("id"),
            "direction": "incoming" if call.get("inbound") else "outgoing",
            "status": call.get("status"),
            "contact_id": call.get("contact_id"),
            "contact": contact.get("name"),
            "company": contact.get("organization_name"),
            "from": call.get("from_number"),
            "to": call.get("to_number"),
            "start_time": call.get("start_time"),
            "seconds": seconds,
            "note": call.get("note") or call.get("note_text"),
            "outcome_id": call.get("phone_call_outcome_id"),
            "recording_url": call.get("recording_url"),
            "user_id": call.get("user_id"),
        }
    )


def lean_conversation(talk: Dict[str, Any]) -> Dict[str, Any]:
    return compact(
        {
            "id": talk.get("id"),
            "topic": talk.get("topic"),
            "kind": talk.get("conversation_type"),
            "start_time": talk.get("start_time"),
            "seconds": talk.get("duration"),
            "host": talk.get("host"),
            "people": talk.get("participant_names"),
            "accounts": talk.get("account_names")
            or [a.get("name") for a in listed(talk.get("accounts"))],
            "deals": [
                pick(d, "id", "name")
                for d in listed(talk.get("deals") or talk.get("opportunities"))
            ],
            "state": talk.get("state"),
        }
    )


def transcript(lines: Any) -> str:
    """Spoken lines as text, one line per speaker turn."""
    turns: List[List[str]] = []
    for line in listed(lines):
        if not isinstance(line, dict) or not line.get("spoken_sentence"):
            continue
        who = str(line.get("participant_name") or "Unknown")
        if turns and turns[-1][0] == who:
            turns[-1].append(line["spoken_sentence"])
        else:
            turns.append([who, line["spoken_sentence"]])
    return "\n".join(f"{t[0]}: {' '.join(t[1:])}" for t in turns)


# ── words the agent uses for Apollo's own ───────────────────────────────

TASK_TYPES = {
    "call": "call",
    "email": "outreach_manual_email",
    "linkedin_connect": "linkedin_step_connect",
    "linkedin_message": "linkedin_step_message",
    "linkedin_view": "linkedin_step_view_profile",
    "linkedin_interact": "linkedin_step_interact_post",
    "todo": "action_item",
}

STEP_TYPES = {
    **TASK_TYPES,
    "email": "auto_email",
    "manual_email": "manual_email",
}
_WITH_TEXT = {
    "auto_email",
    "manual_email",
    "linkedin_step_message",
    "linkedin_step_connect",
}


def word(value: Any, words: Dict[str, str], what: str) -> str:
    """Apollo's word for the agent's; Apollo's own word is fine too."""
    text = str(value or "").strip().lower()
    if text in words:
        return words[text]
    if text in words.values():
        return text
    raise ValueError(f"Unknown {what} '{value}'. Use one of: {', '.join(words)}.")


def sequence_steps(steps: Any) -> List[Dict[str, Any]]:
    """Steps as Apollo wants them. The first email opens a thread; a later one
    without its own subject replies in it."""
    out: List[Dict[str, Any]] = []
    threaded = False
    for number, step in enumerate(listed(steps), 1):
        if not isinstance(step, dict):
            raise ValueError("Each step is an object with type, subject and body.")
        kind = word(step.get("type") or "email", STEP_TYPES, "step type")
        text = step.get("body") or ""
        subject = step.get("subject") or ""
        mail = kind in ("auto_email", "manual_email")
        if mail and not text:
            raise ValueError(f"Step {number} is an email and needs a body.")
        if mail and not threaded and not subject:
            raise ValueError(f"Step {number} is the first email and needs a subject.")
        if step.get("wait_minutes") is not None:
            wait, unit = int(step["wait_minutes"]), "minute"
        elif step.get("wait_days") is not None:
            wait, unit = int(step["wait_days"]), "day"
        else:
            wait, unit = (30, "minute") if number == 1 else (3, "day")
        item: Dict[str, Any] = {"type": kind, "wait_time": wait, "wait_mode": unit}
        note = step.get("note") or (text if kind not in _WITH_TEXT else None)
        if note and not mail:
            item["note"] = note
        if kind != "auto_email" and step.get("priority"):
            item["priority"] = step["priority"]
        if text and kind in _WITH_TEXT:
            reply = mail and threaded and not subject
            touch: Dict[str, Any] = {
                "type": "reply_to_thread" if reply else "new_thread",
                "status": "approved",
                "emailer_template": clean(
                    {"subject": subject, "body_html": to_html(text) if mail else text}
                ),
            }
            if mail:
                touch["include_signature"] = bool(step.get("signature", True))
                threaded = True
            item["emailer_touches"] = [touch]
        out.append(item)
    return out


# ── reports ─────────────────────────────────────────────────────────────

_CONTACT_METRICS = {
    "num_contacts",
    "num_crm_contacts",
    "num_salesforce_contacts",
    "num_salesforce_leads",
    "num_contacts_with_job_change",
    "num_contacts_with_missing_email",
    "num_total_contacts_in_sequence",
    "num_total_accounts_in_sequence",
}
_ACCOUNT_METRICS = {
    "num_accounts",
    "revenue_amount",
    "avg_revenue_amount",
    "num_crm_accounts",
}
_DEAL_METRICS = {
    "num_opportunities",
    "num_won",
    "num_closed",
    "won_amount",
    "avg_won_amount",
    "total_forecasted_revenue",
    "avg_forecasted_revenue",
    "deal_amount",
    "avg_deal_amount",
    "avg_salescycle_days",
    "percent_win_rate",
    "pipeline_amount",
}
_TALK_METRICS = {
    "num_meetings_held",
    "speaker_switches",
    "avg_longest_customer_story",
    "avg_patience",
    "avg_talk_ratio",
    "avg_question_rate",
    "avg_longest_monologue",
    "avg_conversation_duration",
    "total_conversation_duration",
}


def report_metric(name: Any) -> Dict[str, str]:
    """A metric with the date and user columns it is counted by. Apollo does
    not check them: the wrong ones give an empty report."""
    metric = str(name or "").strip()
    when, who = "activity_datetime", "user_id"
    if metric == "email_daily_limit":
        when = "created_at"
    elif metric == "email_deliverability_score":
        when = "date_from"
    elif "tasks" in metric or metric in (
        "num_phone_calls_scheduled",
        "num_phone_calls_completed",
    ):
        when = "task_created_at"
    elif metric in _CONTACT_METRICS:
        when, who = "contact_created_at", "owner_id"
    elif metric in _ACCOUNT_METRICS:
        when, who = "account_created_at", "account_owner_id"
    elif metric in _DEAL_METRICS:
        when, who = "opportunity_created_at", "opportunity_owner_id"
    elif metric in _TALK_METRICS or metric.startswith("num_conversations_"):
        when, who = "start_time", "nested_participant_user_ids"
    return {
        "value": metric,
        "smart_datetime_reference": when,
        "smart_user_id_reference": who,
    }


DIMENSIONS = {
    "user": "smart_user_id",
    "team": "smart_subteam_id",
    "hour": "smart_datetime_hour_of_day",
    "weekday": "smart_datetime_day_of_week",
    "day": "smart_datetime_day",
    "week": "smart_datetime_week",
    "month": "smart_datetime_month",
    "sequence": "emailer_campaign_id",
    "template": "emailer_template_id",
    "step": "emailer_step_id",
    "mailbox": "email_account_id",
    "contact": "contact_id",
    "contact_stage": "contact_stage_id",
    "title": "person_title_unanalyzed",
    "seniority": "person_seniority",
    "country": "person_location_country",
    "account": "account_id",
    "account_stage": "account_stage_id",
    "industry": "organization_industries",
    "company_size": "organization_num_current_employees",
    "deal_stage": "opportunity_stage_id",
    "deal_owner": "opportunity_owner_id",
    "pipeline": "opportunity_pipeline_id",
    "call_outcome": "phone_call_outcome_id",
    "task_type": "task_type",
    "task_status": "task_status",
}
_DIMENSION_NAMES = {v: k for k, v in DIMENSIONS.items()}


def report_rows(table: Any) -> List[Dict[str, Any]]:
    """Nested buckets as flat rows: one column per dimension, then metrics.
    Apollo gives percentages as 0 to 1; here they are 0 to 100."""
    if not isinstance(table, dict):
        return []
    split = next(
        (k for k, v in table.items() if isinstance(v, dict) and "buckets" in v), None
    )
    if split is None:
        numbers = {
            k: round(v * 100, 1)
            if k.startswith("percent_") and isinstance(v, (int, float))
            else v
            for k, v in table.items()
            if not k.endswith("_denominator")
        }
        return [numbers] if numbers else []
    name = _DIMENSION_NAMES.get(split, split)
    rows: List[Dict[str, Any]] = []
    for bucket in table[split]["buckets"]:
        key = bucket.get("key")
        head = {name: bucket.get("readable_key") or key}
        if ID.match(str(key)):
            head[f"{name}_id"] = key
        rest = {k: v for k, v in bucket.items() if k not in ("key", "readable_key")}
        rows.extend({**head, **row} for row in report_rows(rest) or [{}])
    return rows
