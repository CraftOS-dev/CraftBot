"""Questions the agent asks the user in chat (send_message's ``questions``).

One message asks a SET of up to ``MAX_QUESTIONS`` short questions; the chat
shows them as a question card under the message's bubble, which carries the
context. A set stays open until the user answers it (every question answered
or skipped, all answers delivered together as one user message) or writes in
the chat input instead, which closes it. A session holds at most one open
set: a send_message asking new questions while one is open is not delivered,
and the agent is told why in its event stream.

The chat storage is the record of what the user did with a set (its
``question_response``), so it is also what decides whether a set is open.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

MAX_QUESTIONS = 4
MIN_OPTIONS = 2
MAX_OPTIONS = 5
# The question line on the card. Context goes in the message bubble above it.
QUESTION_MAX_CHARS = 120


def normalize_questions(raw: Any) -> List[Dict[str, Any]]:
    """The questions of a send_message call in the shape the chat stores:
    ``[{"question", "options", "allowFreeText", "multiSelect"}]``.

    Raises:
        ValueError: with a message for the agent when the call breaks a rule.
    """
    if raw is None or raw == []:
        return []
    if not isinstance(raw, list):
        raise ValueError(
            "questions must be a list of objects with question and options."
        )
    if len(raw) > MAX_QUESTIONS:
        raise ValueError(
            f"Ask at most {MAX_QUESTIONS} questions in one message; this call "
            f"has {len(raw)}."
        )
    questions: List[Dict[str, Any]] = []
    for number, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError(
                f"Question {number} must be an object with question and options."
            )
        text = " ".join(str(item.get("question") or "").split())
        if not text:
            raise ValueError(f"Question {number} has no question text.")
        if len(text) > QUESTION_MAX_CHARS:
            raise ValueError(
                f"Question {number} is {len(text)} characters; the limit is "
                f"{QUESTION_MAX_CHARS}. Make each question one short sentence "
                "and put the context in message, which the user reads first."
            )
        raw_options = item.get("options")
        if not isinstance(raw_options, list):
            raise ValueError(f"Question {number} needs a list of options.")
        options: List[str] = []
        for option in raw_options:
            label = " ".join(str(option).split())
            if label and label not in options:
                options.append(label)
        if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
            raise ValueError(
                f"Question {number} needs {MIN_OPTIONS} to {MAX_OPTIONS} distinct "
                f"options; it has {len(options)}."
            )
        questions.append(
            {
                "question": text,
                "options": options,
                "allowFreeText": bool(item.get("allow_free_text", True)),
                "multiSelect": bool(item.get("multi_select", False)),
            }
        )
    return questions


def checked_answers(
    questions: List[Dict[str, Any]], answers: Any
) -> Optional[List[Optional[List[str]]]]:
    """The user's answers to a set, one per question: the options picked
    (several on a checklist question) plus at most one typed answer, or None
    when skipped. Returns None when they do not fit the set (wrong count,
    several picks on a one-answer question, or a typed answer to a question
    that accepts only its options)."""
    if not isinstance(answers, list) or len(answers) != len(questions):
        return None
    checked: List[Optional[List[str]]] = []
    for question, answer in zip(questions, answers):
        if answer is None:
            checked.append(None)
            continue
        if not isinstance(answer, list) or not all(isinstance(a, str) for a in answer):
            return None
        picked: List[str] = []
        for item in answer:
            text = item.strip()
            if text and text not in picked:
                picked.append(text)
        if not picked:
            checked.append(None)
            continue
        typed = [text for text in picked if text not in question["options"]]
        if len(typed) > 1 or (typed and not question.get("allowFreeText", True)):
            return None
        if len(picked) > 1 and not question.get("multiSelect"):
            return None
        checked.append(picked)
    return checked


def open_question_sets(session_id: str) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """The session's open sets as (message id, questions), oldest first.
    Blocking (SQLite): call it off the event loop."""
    from app.usage.chat_storage import get_chat_storage

    return get_chat_storage().get_open_question_sets(session_id)


def refuse_new_set(session_id: str, open_sets: list) -> str:
    """Tell the agent, in its event stream, that its new questions were not
    delivered because a set is still open. Returns the action's short error."""
    from agent_core.core.event_stream.event import EventType
    from app.internal_action_interface import InternalActionInterface

    asked = " | ".join(
        f'"{question["question"]}"'
        for _, questions in open_sets
        for question in questions
    )
    InternalActionInterface.state_manager.event_stream_manager.log(
        "warning",
        "Your send_message was NOT delivered: it asked new questions while the "
        f"user has not answered your previous ones ({asked}). Only one set of "
        "questions can be open at a time. The user's answers, or their next "
        "message, arrive as a user message. Until then, do not ask new "
        "questions; send a message without questions if you need to tell "
        "the user something.",
        "WARN",
        event_type=EventType.INTERNAL,
        task_id=session_id,
    )
    return "Not delivered: your previous questions are still open (see the warning)."
