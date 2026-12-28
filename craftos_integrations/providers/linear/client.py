"""Linear client: issues, projects, initiatives, cycles, docs and inbox.

One GraphQL endpoint. Callers name things the way people do ("ENG", "Ada",
"In Progress", a link, "ENG-123"); ``_ids`` turns all names of one call into
ids with a single request, and an unknown name answers with the names there
are. Answers use GraphQL aliases and ``flat`` to stay short.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import httpx

from ... import IntegrationSpec, register_client
from ...helpers import Result
from .._rest import (
    FILE_TIMEOUT,
    ApiError,
    RestClient,
    RestCredential,
    SignIn,
    clean,
    compact,
    ok,
    read_file,
    save_file,
    within,
)

API = "https://api.linear.app/graphql"
FILES_HOST = "https://uploads.linear.app/"
PRIORITIES = {"none": 0, "urgent": 1, "high": 2, "medium": 3, "low": 4}
CLOSED = ["completed", "canceled", "duplicate"]
STATE_TYPES = {"triage", "backlog", "unstarted", "started", *CLOSED}

_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
_ISSUE_LINK = re.compile(r"/issue/([a-z0-9]+-\d+)", re.I)
_PAGE_LINK = re.compile(r"linear\.app/.+?/(?:[^/?#]*-)?([0-9a-f]{12})(?=[/?#]|$)", re.I)

ISSUE = (
    "id: identifier title url status: state{name} priority: priorityLabel "
    "assignee{name} labels{nodes{name}} project{name} "
    "milestone: projectMilestone{name} cycle{number} estimate due: dueDate "
    "team{key} parent{id: identifier} updated: updatedAt"
)
COMMENT = (
    "id body by: user{name} app: botActor{name} created: createdAt "
    "reply_to: parentId resolved: resolvedAt"
)
ISSUE_DETAIL = (
    f"{ISSUE} description creator{{name}} created: createdAt started: startedAt "
    "completed: completedAt archived: archivedAt branch: branchName "
    "sub_issues: children(first: 50){nodes{id: identifier title status: state{name}}} "
    "relations(first: 50){nodes{relation_id: id type issue: relatedIssue{"
    "id: identifier title}}} "
    "incoming: inverseRelations(first: 50){nodes{relation_id: id type issue{"
    "id: identifier title}}} "
    "attachments(first: 50){nodes{id title subtitle url}} "
    "documents(first: 20){nodes{id title url}} "
    f"comments(first: 50){{nodes{{{COMMENT}}}}}"
)
PROJECT = (
    "id name url status{name} health progress lead{name} teams{nodes{key}} "
    "priority: priorityLabel start: startDate target: targetDate summary: description "
    "updated: updatedAt"
)
UPDATE = "id health body by: user{name} created: createdAt url"
MILESTONE = "id name target: targetDate status progress description"
PROJECT_DETAIL = (
    f"{PROJECT} content members{{nodes{{name}}}} "
    f"milestones: projectMilestones(first: 50){{nodes{{{MILESTONE}}}}} "
    f"updates: projectUpdates(first: 5){{nodes{{{UPDATE}}}}} "
    "initiatives{nodes{name}} documents(first: 30){nodes{id title url}} "
    "links: externalLinks{nodes{label url}}"
)
INITIATIVE = (
    "id name url status health owner{name} target: targetDate summary: description "
    "updated: updatedAt"
)
CYCLE = (
    "id number name team{key} starts: startsAt ends: endsAt progress "
    "active: isActive description"
)
LABEL = "id name color description team{key} group: parent{name} is_group: isGroup"
DOCUMENT = (
    "id title url project{name} issue{id: identifier} initiative{name} team{key} "
    "creator{name} updated: updatedAt"
)
USER = "id name nickname: displayName email active admin"


@dataclass
class LinearCredential(RestCredential):
    workspace_id: str = ""
    workspace: str = ""


SIGN_IN = SignIn(
    authorize_url="https://linear.app/oauth/authorize",
    token_url="https://api.linear.app/oauth/token",
    scopes=("read", "write"),
    separator=",",
    id_key="LINEAR_SHARED_CLIENT_ID",  # a public client: PKCE, no secret
    extra={"prompt": "consent"},  # the page where the workspace is chosen
    has_chooser=True,
)

LINEAR = IntegrationSpec(
    name="linear",
    platform_id="linear",
    cred_class=LinearCredential,
    cred_file="linear.json",
)


class Kind(NamedTuple):
    """How to find one kind of thing by its name."""

    field: str
    filter: str
    names: Tuple[str, ...]  # fields a name may match
    team: bool = False  # belongs to a team
    slug: bool = False  # its links carry a slugId


KINDS = {
    "team": Kind("teams", "TeamFilter", ("key", "name")),
    "user": Kind("users", "UserFilter", ("email", "name", "displayName")),
    "status": Kind("workflowStates", "WorkflowStateFilter", ("name",), team=True),
    "label": Kind("issueLabels", "IssueLabelFilter", ("name",), team=True),
    "project": Kind("projects", "ProjectFilter", ("name",), slug=True),
    "milestone": Kind("projectMilestones", "ProjectMilestoneFilter", ("name",)),
    "initiative": Kind("initiatives", "InitiativeFilter", ("name",), slug=True),
    "document": Kind("documents", "DocumentFilter", ("title",), slug=True),
    "cycle": Kind("cycles", "CycleFilter", ("name",), team=True),
    "view": Kind("customViews", "CustomViewFilter", ("name",)),
}
CYCLES = {"current": "isActive", "next": "isNext", "previous": "isPrevious"}


def flat(value: Any) -> Any:
    """``{"nodes": [...]}`` becomes a list and ``{"name": "Ada"}`` the name."""
    if isinstance(value, list):
        return [flat(v) for v in value]
    if isinstance(value, dict):
        if len(value) == 1:
            return flat(next(iter(value.values())))
        return compact({k: flat(v) for k, v in value.items()})
    return value


def issue_ref(value: Any) -> str:
    """``ENG-123`` or an id, also from a link."""
    given = str(value or "").strip()
    link = _ISSUE_LINK.search(given)
    ref = link[1] if link else given
    if not ref:
        raise ValueError("Say which issue: ENG-123 or its link.")
    return ref if _UUID.fullmatch(ref) else ref.upper()


def priority_of(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    given = str(value).strip().lower()
    if given in PRIORITIES:
        return PRIORITIES[given]
    if given in {"0", "1", "2", "3", "4"}:
        return int(given)
    raise ValueError("priority is urgent, high, medium, low or none.")


def nothing(value: Any) -> bool:
    return str(value).strip().lower() in {"none", "null", "nobody"}


def scope_of(kind: str, team: str, project: str) -> Dict[str, Any]:
    """The filter for the team or project a name is looked up in."""
    if team and kind == "label":  # workspace labels have no team
        return {"team": {"or": [{"null": True}, {"id": {"eq": team}}]}}
    if team and KINDS[kind].team:
        return {"team": {"id": {"eq": team}}}
    if project and kind == "milestone":
        return {"project": {"id": {"eq": project}}}
    return {}


def name_filter(kind: str, given: str, team: str = "", project: str = "") -> Dict:
    """The filter that finds what ``given`` names."""
    how, scope, low = KINDS[kind], scope_of(kind, team, project), given.lower()
    if kind == "user" and low == "me":
        return {"isMe": {"eq": True}}
    if kind == "cycle" and low in CYCLES:
        return {**scope, CYCLES[low]: {"eq": True}}
    if kind == "cycle" and given.isdigit():
        return {**scope, "number": {"eq": int(given)}}
    link = _PAGE_LINK.search(given) if how.slug else None
    if link:
        return {"slugId": {"eq": link[1]}}
    return {**scope, "or": [{n: {"containsIgnoreCase": given}} for n in how.names]}


@register_client
class LinearClient(RestClient):
    spec = LINEAR
    PLATFORM_ID = LINEAR.platform_id
    SERVICE = "Linear"
    BASE = API
    CREDENTIAL = LinearCredential
    SIGN_IN = SIGN_IN

    # ── transport ────────────────────────────────────────────────────

    def _auth(self, token: str) -> Dict[str, str]:
        """An API key goes as it is; a sign-in token as Bearer."""
        oauth = self._load().kind == "oauth"
        return {"Authorization": f"Bearer {token}" if oauth else token}

    @staticmethod
    def _errors(response: httpx.Response) -> List[Dict[str, Any]]:
        try:
            body = response.json()
        except ValueError:
            return []
        errors = body.get("errors") if isinstance(body, dict) else None
        return [e for e in errors or [] if isinstance(e, dict)]

    def _busy(self, response: httpx.Response, safe: bool) -> bool:
        limited = any(
            (e.get("extensions") or {}).get("code") == "RATELIMITED"
            for e in self._errors(response)
        )
        return limited or super()._busy(response, safe)

    def _pause(self, response: httpx.Response, attempt: int) -> float:
        """The hourly budget refills all the time, so a short wait helps,
        unless nothing is left."""
        left = response.headers.get("x-ratelimit-requests-remaining")
        reset = response.headers.get("x-ratelimit-requests-reset") or ""
        if left == "0" and reset.isdigit():
            return max(int(reset) / 1000 - time.time(), 1.0)
        return super()._pause(response, attempt)

    def _problem(self, response: httpx.Response, body: Any) -> str:
        """GraphQL errors arrive with any HTTP status, also 200."""
        words: List[str] = []
        for error in self._errors(response):
            more = error.get("extensions") or {}
            if more.get("code") == "AUTHENTICATION_ERROR":
                return (
                    "Linear does not accept this sign-in any more. Reconnect Linear "
                    "in Settings."
                )
            said = more.get("userPresentableMessage") or error.get("message")
            if said and str(said) not in words:
                words.append(str(said))
        return " ".join(words) or super()._problem(response, body)

    def _gql(self, query: str, variables: Dict[str, Any], safe: bool = True) -> Any:
        body = self._call(
            "POST", "", json={"query": query, "variables": variables}, safe=safe
        )
        return (body.get("data") if isinstance(body, dict) else None) or {}

    def _mutate(self, field: str, types: Dict[str, str], returns: str = "", **values):
        """One change. ``types`` names its arguments; the ones without a value
        are left out."""
        used = {k: t for k, t in types.items() if values.get(k) is not None}
        head = ", ".join(f"${k}: {t}" for k, t in used.items())
        args = ", ".join(f"{k}: ${k}" for k in used)
        query = f"mutation({head}) {{ done: {field}({args}) {{ success {returns} }} }}"
        done = self._gql(query, {k: values[k] for k in used}, safe=False).get("done")
        if not (done or {}).get("success"):
            raise ApiError("Linear did not make the change.")
        return done

    def _page(
        self,
        key: str,
        field: str,
        kind: str,
        fields: str,
        filter: Dict[str, Any],
        limit: int,
        page: Optional[str],
        order: str = "",
    ) -> Result:
        """One page of a list."""
        sort = f", orderBy: {order}" if order else ""
        rows = self._gql(
            f"query($filter: {kind}, $first: Int, $after: String) {{ "
            f"rows: {field}(filter: $filter, first: $first, after: $after{sort}) {{ "
            f"nodes {{ {fields} }} pageInfo {{ hasNextPage endCursor }} }} }}",
            clean({"filter": filter or None, "first": within(limit), "after": page}),
        ).get("rows")
        return ok(self._listed(rows, key))

    @staticmethod
    def _listed(rows: Any, key: str) -> Dict[str, Any]:
        rows = rows or {}
        info = rows.get("pageInfo") or {}
        more = info.get("endCursor") if info.get("hasNextPage") else None
        return clean(
            {key: [flat(node) for node in rows.get("nodes") or []], "next": more}
        )

    # ── names to ids ─────────────────────────────────────────────────

    def _ids(
        self, wanted: Dict[str, Tuple[str, Any]], team: str = "", project: str = ""
    ) -> Dict[str, str]:
        """Ids for names, in one request: ``{"assignee": ("user", "Ada")}``.

        ``team`` and ``project`` (ids) narrow the search. Empty names are left
        out; an unknown name fails with the names there are."""
        found: Dict[str, str] = {}
        asked: Dict[str, Tuple[str, str]] = {}
        for key, (kind, value) in wanted.items():
            given = str(value or "").strip()
            if _UUID.fullmatch(given):
                found[key] = given
            elif given:
                asked[key] = (kind, given)
        if not asked:
            return found
        heads, parts, variables = [], [], {}
        for n, (kind, given) in enumerate(asked.values()):
            how = KINDS[kind]
            fields = " ".join(["id", *how.names])
            fields += " number team{key}" if kind == "cycle" else ""
            heads.append(f"$f{n}: {how.filter}")
            parts.append(
                f"r{n}: {how.field}(filter: $f{n}, first: 50) {{ nodes {{ {fields} }} }}"
            )
            variables[f"f{n}"] = name_filter(kind, given, team, project)
        data = self._gql(
            f"query({', '.join(heads)}) {{ {' '.join(parts)} }}", variables
        )
        for n, (key, (kind, given)) in enumerate(asked.items()):
            rows = (data.get(f"r{n}") or {}).get("nodes") or []
            found[key] = self._choose(kind, given, rows, team, project)
        return found

    def _choose(
        self, kind: str, given: str, rows: List[Any], team: str, project: str
    ) -> str:
        """The row meant by ``given``: the exact name, else the only match."""
        names, low = KINDS[kind].names, given.lower()
        exact = [
            r for r in rows if any(str(r.get(n) or "").lower() == low for n in names)
        ]
        fit = exact or rows
        if len(fit) == 1:
            return fit[0]["id"]
        if fit:
            seen = ", ".join(self._called(kind, r) for r in fit[:10])
            raise ValueError(
                f"Several match the {kind} '{given}': {seen}. Give its id."
            )
        known = self._known(kind, team, project)
        more = f" There are: {known}." if known else ""
        raise ValueError(f"Linear has no {kind} '{given}'.{more}")

    @staticmethod
    def _called(kind: str, row: Dict[str, Any]) -> str:
        said = [str(row[n]) for n in KINDS[kind].names if row.get(n)][:2]
        if kind == "cycle":
            said = [f"{(row.get('team') or {}).get('key')} cycle {row.get('number')}"]
        return f"{' / '.join(said)} (id {row['id']})"

    def _known(self, kind: str, team: str, project: str) -> str:
        """Names to offer after a wrong one."""
        if kind in ("user", "document", "cycle"):
            return ""
        how = KINDS[kind]
        data = self._gql(
            f"query($filter: {how.filter}) {{ rows: {how.field}(filter: $filter, "
            f"first: 30) {{ nodes {{ {how.names[0]} }} }} }}",
            {"filter": scope_of(kind, team, project)},
        )
        rows = (data.get("rows") or {}).get("nodes") or []
        return ", ".join(dict.fromkeys(str(r.get(how.names[0])) for r in rows))

    def _id(self, kind: str, value: Any, team: str = "", project: str = "") -> str:
        if not str(value or "").strip():
            raise ValueError(f"Say which {kind}.")
        return self._ids({"it": (kind, value)}, team, project)["it"]

    def _issue_rows(self, issues: List[Any]) -> List[Dict[str, Any]]:
        """Ids, teams and projects of issues, in one request."""
        refs = [issue_ref(i) for i in issues]
        heads = ", ".join(f"$i{n}: String!" for n in range(len(refs)))
        parts = " ".join(
            f"i{n}: issue(id: $i{n}) {{ id team{{id}} project{{id}} }}"
            for n in range(len(refs))
        )
        data = self._gql(
            f"query({heads}) {{ {parts} }}", {f"i{n}": r for n, r in enumerate(refs)}
        )
        return [data[f"i{n}"] for n in range(len(refs))]

    def _home_team(self, team: Optional[str], parent: Optional[str] = None) -> str:
        """The team to work in: the named one, the parent issue's, or the only
        one the user is in."""
        if team:
            return self._id("team", team)
        if parent:
            return self._issue_rows([parent])[0]["team"]["id"]
        data = self._gql(
            "query { viewer { id teams(first: 50) { nodes { id key name } } } }", {}
        )
        teams = data["viewer"]["teams"]["nodes"]
        if len(teams) == 1:
            return teams[0]["id"]
        names = ", ".join(f"{t['key']} ({t['name']})" for t in teams)
        raise ValueError(f"Say which team. The user is in: {names or 'no team'}.")

    # ── issues ───────────────────────────────────────────────────────

    def list_issues(
        self,
        team: Optional[str] = None,
        assignee: Optional[str] = None,
        status: str = "open",
        label: Optional[str] = None,
        project: Optional[str] = None,
        cycle: Optional[str] = None,
        priority: Optional[str] = None,
        created_after: Optional[str] = None,
        updated_after: Optional[str] = None,
        due_before: Optional[str] = None,
        limit: int = 30,
        page: Optional[str] = None,
    ) -> Result:
        nobody = bool(assignee) and nothing(assignee)
        where = self._ids(
            {
                "team": ("team", team),
                "assignee": ("user", None if nobody else assignee),
                "project": ("project", project),
            }
        )
        filter: Dict[str, Any] = {k: {"id": {"eq": i}} for k, i in where.items()}
        if nobody:
            filter["assignee"] = {"null": True}
        wanted = (status or "all").strip()
        if wanted.lower() == "open":
            filter["state"] = {"type": {"nin": CLOSED}}
        elif wanted.lower() in STATE_TYPES:
            filter["state"] = {"type": {"eq": wanted.lower()}}
        elif wanted.lower() != "all":
            filter["state"] = {"name": {"eqIgnoreCase": wanted}}
        if label:
            filter["labels"] = {"some": {"name": {"eqIgnoreCase": label.strip()}}}
        if cycle:
            filter["cycle"] = name_filter("cycle", cycle.strip(), where.get("team", ""))
        if priority:
            filter["priority"] = {"eq": priority_of(priority)}
        for field, test, value in (
            ("createdAt", "gte", created_after),
            ("updatedAt", "gte", updated_after),
            ("dueDate", "lte", due_before),
        ):
            if value:
                filter[field] = {test: value}
        return self._page(
            "issues", "issues", "IssueFilter", ISSUE, filter, limit, page, "updatedAt"
        )

    def search_issues(
        self,
        text: str,
        team: Optional[str] = None,
        include_comments: bool = True,
        include_archived: bool = False,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        rows = self._gql(
            "query($term: String!, $first: Int, $after: String, $comments: Boolean, "
            "$archived: Boolean, $team: String) { rows: searchIssues(term: $term, "
            "first: $first, after: $after, includeComments: $comments, "
            "includeArchived: $archived, teamId: $team) { nodes { "
            f"{ISSUE} }} pageInfo {{ hasNextPage endCursor }} }} }}",
            clean(
                {
                    "term": text,
                    "first": within(limit),
                    "after": page,
                    "comments": include_comments,
                    "archived": include_archived,
                    "team": self._ids({"team": ("team", team)}).get("team"),
                }
            ),
        ).get("rows")
        return ok(self._listed(rows, "issues"))

    def get_issue(self, issue: str) -> Result:
        data = self._gql(
            f"query($id: String!) {{ issue(id: $id) {{ {ISSUE_DETAIL} }} }}",
            {"id": issue_ref(issue)},
        )
        return ok(flat(data["issue"]))

    def _issue_input(
        self, given: Dict[str, Any], team: str, project: str = ""
    ) -> Dict[str, Any]:
        """The fields of an issue, with every name turned into an id. "none"
        empties a field."""
        body = clean(
            {
                "title": given.get("title"),
                "description": given.get("description"),
                "priority": priority_of(given.get("priority")),
                "estimate": given.get("estimate"),
            }
        )
        wanted: Dict[str, Tuple[str, Any]] = {}
        single = {
            "assignee": ("assigneeId", "user"),
            "status": ("stateId", "status"),
            "project": ("projectId", "project"),
            "cycle": ("cycleId", "cycle"),
        }
        for name, (field, kind) in single.items():
            value = given.get(name)
            if value and nothing(value):
                body[field] = None
            elif value:
                wanted[field] = (kind, value)
        lists = {
            "labels": "labelIds",
            "add_labels": "addedLabelIds",
            "remove_labels": "removedLabelIds",
        }
        for name, field in lists.items():
            for n, label in enumerate(given.get(name) or []):
                wanted[f"{field}:{n}"] = ("label", label)
        ids = self._ids(wanted, team)
        body.update({k: i for k, i in ids.items() if ":" not in k})
        for name, field in lists.items():
            if given.get(name) is not None:
                body[field] = [i for k, i in ids.items() if k.startswith(f"{field}:")]
        milestone = given.get("milestone")
        if milestone and nothing(milestone):
            body["projectMilestoneId"] = None
        elif milestone:
            body["projectMilestoneId"] = self._id(
                "milestone", milestone, project=ids.get("projectId") or project
            )
        for name, field in (("parent", "parentId"), ("due_date", "dueDate")):
            value = given.get(name)
            if value and nothing(value):
                body[field] = None
            elif value:
                body[field] = issue_ref(value) if name == "parent" else value
        return body

    def create_issue(
        self,
        title: str,
        team: Optional[str] = None,
        description: Optional[str] = None,
        assignee: Optional[str] = None,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        labels: Optional[List[str]] = None,
        project: Optional[str] = None,
        milestone: Optional[str] = None,
        cycle: Optional[str] = None,
        parent: Optional[str] = None,
        estimate: Optional[int] = None,
        due_date: Optional[str] = None,
    ) -> Result:
        given = dict(locals())
        home = self._home_team(team, parent)
        done = self._mutate(
            "issueCreate",
            {"input": "IssueCreateInput!"},
            f"issue {{ {ISSUE} }}",
            input={**self._issue_input(given, home), "teamId": home},
        )
        return ok(flat(done["issue"]))

    def create_issues(
        self, issues: List[Dict[str, Any]], team: Optional[str] = None
    ) -> Result:
        if not issues or len(issues) > 50:
            raise ValueError("Give 1 to 50 issues.")
        if not all(row.get("title") for row in issues):
            raise ValueError("Every issue needs a title.")
        homes: Dict[Tuple[str, str], str] = {}
        bodies = []
        for row in issues:
            key = (str(row.get("team") or team or ""), str(row.get("parent") or ""))
            if key not in homes:
                homes[key] = self._home_team(key[0], key[1])
            home = homes[key]
            bodies.append({**self._issue_input(row, home), "teamId": home})
        done = self._mutate(
            "issueBatchCreate",
            {"input": "IssueBatchCreateInput!"},
            f"issues {{ {ISSUE} }}",
            input={"issues": bodies},
        )
        return ok({"issues": [flat(i) for i in done["issues"]]})

    def update_issue(
        self,
        issue: str,
        title: Optional[str] = None,
        description: Optional[str] = None,
        status: Optional[str] = None,
        assignee: Optional[str] = None,
        priority: Optional[str] = None,
        labels: Optional[List[str]] = None,
        add_labels: Optional[List[str]] = None,
        remove_labels: Optional[List[str]] = None,
        project: Optional[str] = None,
        milestone: Optional[str] = None,
        cycle: Optional[str] = None,
        parent: Optional[str] = None,
        estimate: Optional[int] = None,
        due_date: Optional[str] = None,
        new_team: Optional[str] = None,
    ) -> Result:
        given = dict(locals())
        row = self._issue_rows([issue])[0]
        # Statuses, labels and cycles are those of the team it moves to.
        team = self._id("team", new_team) if new_team else row["team"]["id"]
        body = self._issue_input(
            given, team, (row.get("project") or {}).get("id") or ""
        )
        if new_team:
            body["teamId"] = team
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._mutate(
            "issueUpdate",
            {"id": "String!", "input": "IssueUpdateInput!"},
            f"issue {{ {ISSUE} }}",
            id=row["id"],
            input=body,
        )
        return ok(flat(done["issue"]))

    def update_issues(
        self,
        issues: List[str],
        status: Optional[str] = None,
        assignee: Optional[str] = None,
        priority: Optional[str] = None,
        labels: Optional[List[str]] = None,
        add_labels: Optional[List[str]] = None,
        remove_labels: Optional[List[str]] = None,
        project: Optional[str] = None,
        cycle: Optional[str] = None,
        due_date: Optional[str] = None,
    ) -> Result:
        """The same change on many issues. A status or label belongs to a
        team, so each team's issues travel together."""
        given = dict(locals())
        if not issues or len(issues) > 50:
            raise ValueError("Name 1 to 50 issues.")
        groups: Dict[str, List[str]] = {}
        for row in self._issue_rows(issues):
            groups.setdefault(row["team"]["id"], []).append(row["id"])
        # Every name is checked before the first change.
        bodies = {team: self._issue_input(given, team) for team in groups}
        if not all(bodies.values()):
            raise ValueError("Give at least one thing to change.")
        changed: List[Any] = []
        for team, ids in groups.items():
            done = self._mutate(
                "issueBatchUpdate",
                {"ids": "[UUID!]!", "input": "IssueUpdateInput!"},
                f"issues {{ {ISSUE} }}",
                ids=ids,
                input=bodies[team],
            )
            changed += [flat(i) for i in done["issues"]]
        return ok({"issues": changed})

    def set_issue_archived(self, issue: str, archived: bool = True) -> Result:
        ref = issue_ref(issue)
        field = "issueArchive" if archived else "issueUnarchive"
        self._mutate(field, {"id": "String!"}, id=ref)
        return ok({"issue": ref, "archived": archived})

    def delete_issue(self, issue: str) -> Result:
        ref = issue_ref(issue)
        self._mutate("issueDelete", {"id": "String!"}, id=ref)
        return ok({"deleted": ref, "note": "It stays in the trash for 30 days."})

    def link_issues(
        self, issue: str, related_issue: str, type: str = "related"
    ) -> Result:
        """``blocked_by`` is a ``blocks`` relation the other way round."""
        first, second, kind = issue_ref(issue), issue_ref(related_issue), type.lower()
        if kind == "blocked_by":
            first, second, kind = second, first, "blocks"
        done = self._mutate(
            "issueRelationCreate",
            {"input": "IssueRelationCreateInput!"},
            "relation: issueRelation { relation_id: id type }",
            input={"issueId": first, "relatedIssueId": second, "type": kind},
        )
        return ok({"issue": first, "related_issue": second, **done["relation"]})

    def unlink_issues(self, relation_id: str) -> Result:
        self._mutate("issueRelationDelete", {"id": "String!"}, id=relation_id)
        return ok({"removed": relation_id})

    def get_issue_history(
        self, issue: str, limit: int = 30, page: Optional[str] = None
    ) -> Result:
        fields = (
            "at: createdAt by: actor{name} app: botActor{name} "
            "from_status: fromState{name} to_status: toState{name} "
            "from_assignee: fromAssignee{name} to_assignee: toAssignee{name} "
            "from_priority: fromPriority to_priority: toPriority "
            "from_title: fromTitle to_title: toTitle from_due: fromDueDate "
            "to_due: toDueDate from_project: fromProject{name} "
            "to_project: toProject{name} from_cycle: fromCycle{number} "
            "to_cycle: toCycle{number} added_labels: addedLabels{name} "
            "removed_labels: removedLabels{name} archived"
        )
        data = self._gql(
            "query($id: String!, $first: Int, $after: String) { issue(id: $id) { "
            f"rows: history(first: $first, after: $after) {{ nodes {{ {fields} }} "
            "pageInfo { hasNextPage endCursor } } } }",
            clean({"id": issue_ref(issue), "first": within(limit), "after": page}),
        )
        return ok(self._listed(data["issue"]["rows"], "changes"))

    def set_issue_subscription(
        self, issue: str, subscribed: bool = True, user: Optional[str] = None
    ) -> Result:
        ref = issue_ref(issue)
        self._mutate(
            "issueSubscribe" if subscribed else "issueUnsubscribe",
            {"id": "String!", "userId": "String"},
            id=ref,
            userId=self._ids({"user": ("user", user)}).get("user"),
        )
        return ok({"issue": ref, "subscribed": subscribed})

    def remind_about_issue(self, issue: str, at: str) -> Result:
        ref = issue_ref(issue)
        self._mutate(
            "issueReminder",
            {"id": "String!", "reminderAt": "DateTime!"},
            id=ref,
            reminderAt=at,
        )
        return ok({"issue": ref, "reminder": at})

    # ── saved views ──────────────────────────────────────────────────

    def list_views(self, limit: int = 50, page: Optional[str] = None) -> Result:
        fields = "id name description shows: modelName team{key} owner{name} shared"
        return self._page(
            "views", "customViews", "CustomViewFilter", fields, {}, limit, page
        )

    def get_view_issues(
        self, view: str, limit: int = 30, page: Optional[str] = None
    ) -> Result:
        found = self._gql(
            "query($id: String!, $first: Int, $after: String) { view: customView("
            "id: $id) { name rows: issues(first: $first, after: $after) { nodes { "
            f"{ISSUE} }} pageInfo {{ hasNextPage endCursor }} }} }} }}",
            clean(
                {"id": self._id("view", view), "first": within(limit), "after": page}
            ),
        )["view"]
        return ok({"view": found["name"], **self._listed(found["rows"], "issues")})

    # ── comments ─────────────────────────────────────────────────────

    def _place(
        self,
        issue: Optional[str],
        project: Optional[str],
        initiative: Optional[str],
        update: Optional[str],
    ) -> Dict[str, str]:
        """Where a comment belongs."""
        if len([p for p in (issue, project, initiative, update) if p]) != 1:
            raise ValueError(
                "Give one of issue, project, initiative or project_update."
            )
        if issue:
            return {"issueId": issue_ref(issue)}
        if project:
            return {"projectId": self._id("project", project)}
        if initiative:
            return {"initiativeId": self._id("initiative", initiative)}
        return {"projectUpdateId": str(update).strip()}

    def list_comments(
        self,
        issue: Optional[str] = None,
        project: Optional[str] = None,
        initiative: Optional[str] = None,
        project_update: Optional[str] = None,
        limit: int = 50,
        page: Optional[str] = None,
    ) -> Result:
        place = self._place(issue, project, initiative, project_update)
        field, found = next(iter(place.items()))
        if field == "issueId" and not _UUID.fullmatch(found):
            found = self._issue_rows([found])[0]["id"]
        return self._page(
            "comments",
            "comments",
            "CommentFilter",
            f"{COMMENT} url",
            {field[:-2]: {"id": {"eq": found}}},
            limit,
            page,
        )

    def add_comment(
        self,
        body: str,
        issue: Optional[str] = None,
        project: Optional[str] = None,
        initiative: Optional[str] = None,
        project_update: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> Result:
        place = self._place(issue, project, initiative, project_update)
        done = self._mutate(
            "commentCreate",
            {"input": "CommentCreateInput!"},
            f"comment {{ {COMMENT} url }}",
            input=clean({**place, "body": body, "parentId": reply_to}),
        )
        return ok(flat(done["comment"]))

    def update_comment(self, comment_id: str, body: str) -> Result:
        done = self._mutate(
            "commentUpdate",
            {"id": "String!", "input": "CommentUpdateInput!"},
            f"comment {{ {COMMENT} url }}",
            id=comment_id,
            input={"body": body},
        )
        return ok(flat(done["comment"]))

    def delete_comment(self, comment_id: str) -> Result:
        self._mutate("commentDelete", {"id": "String!"}, id=comment_id)
        return ok({"deleted": comment_id})

    def resolve_comment(self, comment_id: str, resolved: bool = True) -> Result:
        field = "commentResolve" if resolved else "commentUnresolve"
        self._mutate(field, {"id": "String!"}, id=comment_id)
        return ok({"comment_id": comment_id, "resolved": resolved})

    def add_reaction(
        self,
        emoji: str,
        issue: Optional[str] = None,
        comment_id: Optional[str] = None,
        project_update: Optional[str] = None,
    ) -> Result:
        targets = clean(
            {
                "issueId": issue_ref(issue) if issue else None,
                "commentId": comment_id,
                "projectUpdateId": project_update,
            }
        )
        if len(targets) != 1:
            raise ValueError("Give one of issue, comment_id or project_update.")
        done = self._mutate(
            "reactionCreate",
            {"input": "ReactionCreateInput!"},
            "reaction { id emoji }",
            input={"emoji": emoji, **targets},
        )
        return ok(done["reaction"])

    # ── projects ─────────────────────────────────────────────────────

    def list_projects(
        self,
        search: Optional[str] = None,
        team: Optional[str] = None,
        lead: Optional[str] = None,
        status: Optional[str] = None,
        initiative: Optional[str] = None,
        limit: int = 30,
        page: Optional[str] = None,
    ) -> Result:
        ids = self._ids(
            {
                "accessibleTeams": ("team", team),
                "lead": ("user", lead),
                "initiatives": ("initiative", initiative),
            }
        )
        filter: Dict[str, Any] = {}
        for field, found in ids.items():
            test = {"id": {"eq": found}}
            filter[field] = test if field == "lead" else {"some": test}
        if search:
            filter["name"] = {"containsIgnoreCase": search}
        if status:
            ways = [{k: {"eqIgnoreCase": status}} for k in ("name", "type")]
            filter["status"] = {"or": ways}
        return self._page(
            "projects",
            "projects",
            "ProjectFilter",
            PROJECT,
            filter,
            limit,
            page,
            "updatedAt",
        )

    def get_project(self, project: str) -> Result:
        data = self._gql(
            f"query($id: String!) {{ project(id: $id) {{ {PROJECT_DETAIL} }} }}",
            {"id": self._id("project", project)},
        )
        return ok(flat(data["project"]))

    def _project_status(self, status: str) -> str:
        """Project statuses are a short list without a filter."""
        rows = self._gql(
            "query { rows: projectStatuses(first: 50) { nodes { id name type } } }", {}
        )["rows"]["nodes"]
        wanted = status.strip().lower()
        for key in ("name", "type"):
            for row in rows:
                if str(row.get(key)).lower() == wanted:
                    return row["id"]
        names = ", ".join(r["name"] for r in rows)
        raise ValueError(
            f"Linear has no project status '{status}'. There are: {names}."
        )

    def _project_input(self, given: Dict[str, Any]) -> Dict[str, Any]:
        body = clean(
            {
                "name": given.get("name"),
                "description": given.get("summary"),
                "content": given.get("content"),
                "priority": priority_of(given.get("priority")),
                "startDate": given.get("start_date"),
                "targetDate": given.get("target_date"),
            }
        )
        wanted: Dict[str, Tuple[str, Any]] = {}
        lead = given.get("lead")
        if lead and nothing(lead):
            body["leadId"] = None
        elif lead:
            wanted["leadId"] = ("user", lead)
        lists = {"teams": ("teamIds", "team"), "members": ("memberIds", "user")}
        for name, (field, kind) in lists.items():
            for n, value in enumerate(given.get(name) or []):
                wanted[f"{field}:{n}"] = (kind, value)
        ids = self._ids(wanted)
        body.update({k: i for k, i in ids.items() if ":" not in k})
        for name, (field, _kind) in lists.items():
            if given.get(name) is not None:
                body[field] = [i for k, i in ids.items() if k.startswith(f"{field}:")]
        if given.get("status"):
            body["statusId"] = self._project_status(given["status"])
        return body

    def create_project(
        self,
        name: str,
        teams: Optional[List[str]] = None,
        summary: Optional[str] = None,
        content: Optional[str] = None,
        lead: Optional[str] = None,
        members: Optional[List[str]] = None,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        start_date: Optional[str] = None,
        target_date: Optional[str] = None,
        initiative: Optional[str] = None,
    ) -> Result:
        given = dict(locals())
        given["teams"] = teams or [self._home_team(None)]
        under = self._id("initiative", initiative) if initiative else ""
        made = self._mutate(
            "projectCreate",
            {"input": "ProjectCreateInput!"},
            f"project {{ {PROJECT} }}",
            input=self._project_input(given),
        )["project"]
        if under:
            self._add_to_initiative(under, made["id"])
        return ok(flat(made))

    def _add_to_initiative(self, initiative_id: str, project_id: str) -> None:
        self._mutate(
            "initiativeToProjectCreate",
            {"input": "InitiativeToProjectCreateInput!"},
            input={"initiativeId": initiative_id, "projectId": project_id},
        )

    def update_project(
        self,
        project: str,
        name: Optional[str] = None,
        summary: Optional[str] = None,
        content: Optional[str] = None,
        status: Optional[str] = None,
        lead: Optional[str] = None,
        members: Optional[List[str]] = None,
        teams: Optional[List[str]] = None,
        priority: Optional[str] = None,
        start_date: Optional[str] = None,
        target_date: Optional[str] = None,
    ) -> Result:
        body = self._project_input(dict(locals()))
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._mutate(
            "projectUpdate",
            {"id": "String!", "input": "ProjectUpdateInput!"},
            f"project {{ {PROJECT} }}",
            id=self._id("project", project),
            input=body,
        )
        return ok(flat(done["project"]))

    def delete_project(self, project: str) -> Result:
        found = self._id("project", project)
        self._mutate("projectDelete", {"id": "String!"}, id=found)
        return ok({"deleted": found, "note": "restore_linear_project brings it back."})

    def restore_project(self, project_id: str) -> Result:
        self._mutate("projectUnarchive", {"id": "String!"}, id=project_id)
        return ok({"restored": project_id})

    def list_project_updates(
        self, project: Optional[str] = None, limit: int = 10, page: Optional[str] = None
    ) -> Result:
        found = self._ids({"project": ("project", project)}).get("project")
        return self._page(
            "updates",
            "projectUpdates",
            "ProjectUpdateFilter",
            f"{UPDATE} project{{name}}",
            {"project": {"id": {"eq": found}}} if found else {},
            limit,
            page,
        )

    def post_project_update(
        self, project: str, body: str, health: Optional[str] = None
    ) -> Result:
        done = self._mutate(
            "projectUpdateCreate",
            {"input": "ProjectUpdateCreateInput!"},
            f"update: projectUpdate {{ {UPDATE} }}",
            input=clean(
                {
                    "projectId": self._id("project", project),
                    "body": body,
                    "health": health,
                }
            ),
        )
        return ok(flat(done["update"]))

    def create_milestone(
        self,
        project: str,
        name: str,
        target_date: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Result:
        done = self._mutate(
            "projectMilestoneCreate",
            {"input": "ProjectMilestoneCreateInput!"},
            f"milestone: projectMilestone {{ {MILESTONE} }}",
            input=clean(
                {
                    "projectId": self._id("project", project),
                    "name": name,
                    "targetDate": target_date,
                    "description": description,
                }
            ),
        )
        return ok(flat(done["milestone"]))

    def update_milestone(
        self,
        milestone_id: str,
        name: Optional[str] = None,
        target_date: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Result:
        body = clean(
            {"name": name, "targetDate": target_date, "description": description}
        )
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._mutate(
            "projectMilestoneUpdate",
            {"id": "String!", "input": "ProjectMilestoneUpdateInput!"},
            f"milestone: projectMilestone {{ {MILESTONE} }}",
            id=milestone_id,
            input=body,
        )
        return ok(flat(done["milestone"]))

    def delete_milestone(self, milestone_id: str) -> Result:
        self._mutate("projectMilestoneDelete", {"id": "String!"}, id=milestone_id)
        return ok({"deleted": milestone_id})

    # ── initiatives ──────────────────────────────────────────────────

    def list_initiatives(
        self, status: Optional[str] = None, limit: int = 30, page: Optional[str] = None
    ) -> Result:
        return self._page(
            "initiatives",
            "initiatives",
            "InitiativeFilter",
            INITIATIVE,
            {"status": {"eqIgnoreCase": status}} if status else {},
            limit,
            page,
        )

    def get_initiative(self, initiative: str) -> Result:
        data = self._gql(
            f"query($id: String!) {{ initiative(id: $id) {{ {INITIATIVE} content "
            f"projects(first: 50){{nodes{{{PROJECT}}}}} "
            f"updates: initiativeUpdates(first: 5){{nodes{{{UPDATE}}}}} "
            "documents(first: 30){nodes{id title url}} } }",
            {"id": self._id("initiative", initiative)},
        )
        return ok(flat(data["initiative"]))

    def _initiative_input(self, given: Dict[str, Any]) -> Dict[str, Any]:
        status = given.get("status")
        return clean(
            {
                "name": given.get("name"),
                "description": given.get("summary"),
                "content": given.get("content"),
                "status": status.strip().capitalize() if status else None,
                "ownerId": self._ids({"it": ("user", given.get("owner"))}).get("it"),
                "targetDate": given.get("target_date"),
            }
        )

    def create_initiative(
        self,
        name: str,
        summary: Optional[str] = None,
        content: Optional[str] = None,
        status: Optional[str] = None,
        owner: Optional[str] = None,
        target_date: Optional[str] = None,
    ) -> Result:
        done = self._mutate(
            "initiativeCreate",
            {"input": "InitiativeCreateInput!"},
            f"initiative {{ {INITIATIVE} }}",
            input=self._initiative_input(dict(locals())),
        )
        return ok(flat(done["initiative"]))

    def update_initiative(
        self,
        initiative: str,
        name: Optional[str] = None,
        summary: Optional[str] = None,
        content: Optional[str] = None,
        status: Optional[str] = None,
        owner: Optional[str] = None,
        target_date: Optional[str] = None,
    ) -> Result:
        body = self._initiative_input(dict(locals()))
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._mutate(
            "initiativeUpdate",
            {"id": "String!", "input": "InitiativeUpdateInput!"},
            f"initiative {{ {INITIATIVE} }}",
            id=self._id("initiative", initiative),
            input=body,
        )
        return ok(flat(done["initiative"]))

    def delete_initiative(self, initiative: str) -> Result:
        found = self._id("initiative", initiative)
        self._mutate("initiativeDelete", {"id": "String!"}, id=found)
        return ok({"deleted": found, "note": "It is in Linear's trash."})

    def set_initiative_project(
        self, initiative: str, project: str, included: bool = True
    ) -> Result:
        ids = self._ids(
            {"initiative": ("initiative", initiative), "project": ("project", project)}
        )
        if included:
            self._add_to_initiative(ids["initiative"], ids["project"])
        else:
            rows = self._gql(
                "query($id: String!) { project(id: $id) { id rows: "
                "initiativeToProjects(first: 50) { nodes { id initiative { id } } } } }",
                {"id": ids["project"]},
            )["project"]["rows"]["nodes"]
            link = [r for r in rows if r["initiative"]["id"] == ids["initiative"]]
            if not link:
                raise ValueError("The project is not in this initiative.")
            self._mutate(
                "initiativeToProjectDelete", {"id": "String!"}, id=link[0]["id"]
            )
        return ok({"initiative": initiative, "project": project, "included": included})

    def post_initiative_update(
        self, initiative: str, body: str, health: Optional[str] = None
    ) -> Result:
        done = self._mutate(
            "initiativeUpdateCreate",
            {"input": "InitiativeUpdateCreateInput!"},
            f"update: initiativeUpdate {{ {UPDATE} }}",
            input=clean(
                {
                    "initiativeId": self._id("initiative", initiative),
                    "body": body,
                    "health": health,
                }
            ),
        )
        return ok(flat(done["update"]))

    # ── cycles ───────────────────────────────────────────────────────

    def list_cycles(
        self, team: Optional[str] = None, limit: int = 10, page: Optional[str] = None
    ) -> Result:
        found = self._ids({"team": ("team", team)}).get("team")
        return self._page(
            "cycles",
            "cycles",
            "CycleFilter",
            CYCLE,
            {"team": {"id": {"eq": found}}} if found else {},
            limit,
            page,
        )

    def _cycle_id(self, cycle: str, team: Optional[str]) -> str:
        if _UUID.fullmatch(cycle.strip()):
            return cycle.strip()
        return self._id("cycle", cycle, self._home_team(team))

    def get_cycle(self, cycle: str = "current", team: Optional[str] = None) -> Result:
        found = self._gql(
            f"query($id: String!) {{ cycle(id: $id) {{ {CYCLE} "
            "points: scopeHistory points_done: completedScopeHistory "
            f"issues(first: 100){{nodes{{{ISSUE}}}}} }} }}",
            {"id": self._cycle_id(cycle, team)},
        )["cycle"]
        for key in ("points", "points_done"):  # one value per day
            found[key] = (found.get(key) or [0])[-1]
        return ok(flat(found))

    def update_cycle(
        self,
        cycle: str,
        team: Optional[str] = None,
        name: Optional[str] = None,
        description: Optional[str] = None,
        starts_at: Optional[str] = None,
        ends_at: Optional[str] = None,
    ) -> Result:
        body = clean(
            {
                "name": name,
                "description": description,
                "startsAt": starts_at,
                "endsAt": ends_at,
            }
        )
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._mutate(
            "cycleUpdate",
            {"id": "String!", "input": "CycleUpdateInput!"},
            f"cycle {{ {CYCLE} }}",
            id=self._cycle_id(cycle, team),
            input=body,
        )
        return ok(flat(done["cycle"]))

    # ── labels ───────────────────────────────────────────────────────

    def list_labels(
        self,
        team: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 100,
        page: Optional[str] = None,
    ) -> Result:
        found = self._ids({"team": ("team", team)}).get("team", "")
        filter = scope_of("label", found, "")
        if search:
            filter["name"] = {"containsIgnoreCase": search}
        return self._page(
            "labels", "issueLabels", "IssueLabelFilter", LABEL, filter, limit, page
        )

    def create_label(
        self,
        name: str,
        team: Optional[str] = None,
        color: Optional[str] = None,
        description: Optional[str] = None,
        group: Optional[str] = None,
    ) -> Result:
        home = self._ids({"team": ("team", team)}).get("team", "")
        done = self._mutate(
            "issueLabelCreate",
            {"input": "IssueLabelCreateInput!"},
            f"label: issueLabel {{ {LABEL} }}",
            input=clean(
                {
                    "name": name,
                    "teamId": home,
                    "color": color,
                    "description": description,
                    "parentId": self._id("label", group, home) if group else None,
                }
            ),
        )
        return ok(flat(done["label"]))

    def _label_id(self, label: str, team: Optional[str]) -> str:
        return self._id("label", label, self._id("team", team) if team else "")

    def update_label(
        self,
        label: str,
        name: Optional[str] = None,
        color: Optional[str] = None,
        description: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        body = clean({"name": name, "color": color, "description": description})
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._mutate(
            "issueLabelUpdate",
            {"id": "String!", "input": "IssueLabelUpdateInput!"},
            f"label: issueLabel {{ {LABEL} }}",
            id=self._label_id(label, team),
            input=body,
        )
        return ok(flat(done["label"]))

    def delete_label(self, label: str, team: Optional[str] = None) -> Result:
        self._mutate(
            "issueLabelDelete", {"id": "String!"}, id=self._label_id(label, team)
        )
        return ok({"deleted": label})

    # ── documents ────────────────────────────────────────────────────

    def list_documents(
        self,
        search: Optional[str] = None,
        project: Optional[str] = None,
        limit: int = 30,
        page: Optional[str] = None,
    ) -> Result:
        """With ``search`` the words may be anywhere in the text."""
        found = self._ids({"project": ("project", project)}).get("project")
        filter = {"project": {"id": {"eq": found}}} if found else {}
        if not search:
            return self._page(
                "documents",
                "documents",
                "DocumentFilter",
                DOCUMENT,
                filter,
                limit,
                page,
                "updatedAt",
            )
        rows = self._gql(
            "query($term: String!, $first: Int, $after: String, $filter: "
            "DocumentFilter) { rows: searchDocuments(term: $term, first: $first, "
            f"after: $after, filter: $filter) {{ nodes {{ {DOCUMENT} }} "
            "pageInfo { hasNextPage endCursor } } }",
            clean(
                {
                    "term": search,
                    "first": within(limit),
                    "after": page,
                    "filter": filter or None,
                }
            ),
        ).get("rows")
        return ok(self._listed(rows, "documents"))

    def get_document(self, document: str) -> Result:
        data = self._gql(
            f"query($id: String!) {{ document(id: $id) {{ {DOCUMENT} content "
            f"comments(first: 50){{nodes{{{COMMENT}}}}} }} }}",
            {"id": self._id("document", document)},
        )
        return ok(flat(data["document"]))

    def create_document(
        self,
        title: str,
        content: Optional[str] = None,
        project: Optional[str] = None,
        issue: Optional[str] = None,
        initiative: Optional[str] = None,
        team: Optional[str] = None,
    ) -> Result:
        if len([p for p in (project, issue, initiative, team) if p]) != 1:
            raise ValueError(
                "A document belongs to one place: give project, issue, initiative or "
                "team."
            )
        place = self._ids(
            {
                "projectId": ("project", project),
                "initiativeId": ("initiative", initiative),
                "teamId": ("team", team),
            }
        )
        if issue:
            place = {"issueId": issue_ref(issue)}
        done = self._mutate(
            "documentCreate",
            {"input": "DocumentCreateInput!"},
            f"document {{ {DOCUMENT} }}",
            input=clean({"title": title, "content": content, **place}),
        )
        return ok(flat(done["document"]))

    def update_document(
        self,
        document: str,
        title: Optional[str] = None,
        content: Optional[str] = None,
        project: Optional[str] = None,
    ) -> Result:
        found = self._id("document", document)
        moved = self._ids({"projectId": ("project", project)})
        body = clean({"title": title, "content": content, **moved})
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._mutate(
            "documentUpdate",
            {"id": "String!", "input": "DocumentUpdateInput!"},
            f"document {{ {DOCUMENT} }}",
            id=found,
            input=body,
        )
        return ok(flat(done["document"]))

    def delete_document(self, document: str) -> Result:
        found = self._id("document", document)
        self._mutate("documentDelete", {"id": "String!"}, id=found)
        return ok({"deleted": found, "note": "It is in Linear's trash."})

    # ── files and links ──────────────────────────────────────────────

    def attach_link(self, issue: str, url: str, title: Optional[str] = None) -> Result:
        done = self._mutate(
            "attachmentLinkURL",
            {"issueId": "String!", "url": "String!", "title": "String"},
            "attachment { id title url }",
            issueId=issue_ref(issue),
            url=url,
            title=title,
        )
        return ok(flat(done["attachment"]))

    def upload_file(
        self, file: str, issue: Optional[str] = None, title: Optional[str] = None
    ) -> Result:
        """Upload, and attach when an issue is given. The address also works
        inside Markdown."""
        name, data, kind = read_file(file)
        slot = self._mutate(
            "fileUpload",
            {"contentType": "String!", "filename": "String!", "size": "Int!"},
            "file: uploadFile { uploadUrl assetUrl headers { key value } }",
            contentType=kind,
            filename=name,
            size=len(data),
        )["file"]
        headers = {"Content-Type": kind, "Cache-Control": "public, max-age=31536000"}
        headers.update({h["key"]: h["value"] for h in slot.get("headers") or []})
        self._call(
            "PUT",
            slot["uploadUrl"],
            content=data,
            headers=headers,
            timeout=FILE_TIMEOUT,
            auth=False,
            safe=True,
        )
        address = slot["assetUrl"]
        picture = "!" if kind.startswith("image/") else ""
        out = {"url": address, "markdown": f"{picture}[{name}]({address})"}
        if issue:
            ref = issue_ref(issue)
            done = self._mutate(
                "attachmentCreate",
                {"input": "AttachmentCreateInput!"},
                "attachment { id }",
                input={"issueId": ref, "url": address, "title": title or name},
            )
            out.update(issue=ref, attachment_id=done["attachment"]["id"])
        return ok(out)

    def download_file(
        self, url: str, folder: str, name: Optional[str] = None
    ) -> Result:
        if not url.startswith(FILES_HOST):
            raise ValueError(f"Only files kept in Linear: {FILES_HOST}...")
        response = self._call("GET", url, raw=True, timeout=FILE_TIMEOUT)
        told = re.search(
            r'filename="?([^";]+)', response.headers.get("content-disposition", "")
        )
        called = name or (told[1] if told else Path(url.split("?")[0]).name)
        return ok({"file": save_file(folder, called, response.content)})

    def delete_attachment(self, attachment_id: str) -> Result:
        self._mutate("attachmentDelete", {"id": "String!"}, id=attachment_id)
        return ok({"deleted": attachment_id})

    # ── inbox ────────────────────────────────────────────────────────

    def list_notifications(
        self, unread_only: bool = True, limit: int = 30, page: Optional[str] = None
    ) -> Result:
        fields = (
            "id type at: createdAt read: readAt snoozed_until: snoozedUntilAt "
            "by: actor{name} app: botActor{name} "
            "... on IssueNotification { issue{id: identifier title url} comment{body} } "
            "... on ProjectNotification { project{name url} } "
            "... on InitiativeNotification { initiative{name url} } "
            "... on DocumentNotification { document_id: documentId }"
        )
        result = self._page(
            "notifications",
            "notifications",
            "NotificationFilter",
            fields,
            {},
            limit,
            page,
        )
        if unread_only:  # the API has no filter for it
            rows = result["result"]["notifications"]
            result["result"]["notifications"] = [r for r in rows if not r.get("read")]
        return result

    def _entity(self, notification_id: Optional[str], issue: Optional[str]) -> Dict:
        if bool(notification_id) == bool(issue):
            raise ValueError("Give notification_id or issue.")
        if notification_id:
            return {"id": notification_id}
        return {"issueId": self._issue_rows([issue])[0]["id"]}

    def mark_notifications(
        self,
        notification_id: Optional[str] = None,
        issue: Optional[str] = None,
        read: bool = True,
    ) -> Result:
        types = {"input": "NotificationEntityInput!"}
        values: Dict[str, Any] = {"input": self._entity(notification_id, issue)}
        if read:
            types["readAt"] = "DateTime!"
            now = datetime.now(timezone.utc)
            values["readAt"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        field = "notificationMarkReadAll" if read else "notificationMarkUnreadAll"
        self._mutate(field, types, **values)
        return ok({"read": read})

    def snooze_notifications(
        self,
        until: str,
        notification_id: Optional[str] = None,
        issue: Optional[str] = None,
    ) -> Result:
        self._mutate(
            "notificationSnoozeAll",
            {"input": "NotificationEntityInput!", "snoozedUntilAt": "DateTime!"},
            input=self._entity(notification_id, issue),
            snoozedUntilAt=until,
        )
        return ok({"snoozed_until": until})

    # ── workspace ────────────────────────────────────────────────────

    def get_account(self) -> Result:
        data = self._gql(
            f"query {{ viewer {{ {USER} timezone teams(first: 50){{nodes{{id key name}}}} "
            "} organization { id name urlKey } }",
            {},
        )
        return ok({**flat(data["viewer"]), "workspace": data["organization"]})

    def list_teams(self, limit: int = 50, page: Optional[str] = None) -> Result:
        fields = "id key name description cycles: cyclesEnabled issues: issueCount"
        return self._page("teams", "teams", "TeamFilter", fields, {}, limit, page)

    def get_team(self, team: str) -> Result:
        data = self._gql(
            "query($id: String!) { team(id: $id) { id key name description timezone "
            "cycles: cyclesEnabled estimates: issueEstimationType "
            "default_status: defaultIssueState{name} "
            "statuses: states(first: 50){nodes{name type description}} "
            "labels(first: 100){nodes{name}} "
            "members(first: 100){nodes{name email}} "
            "current_cycle: activeCycle{number starts: startsAt ends: endsAt} "
            "projects(first: 30){nodes{name status{name}}} } }",
            {"id": self._id("team", team)},
        )
        return ok(flat(data["team"]))

    def list_users(
        self,
        search: Optional[str] = None,
        limit: int = 50,
        page: Optional[str] = None,
    ) -> Result:
        filter = name_filter("user", search) if search else {}
        return self._page("users", "users", "UserFilter", USER, filter, limit, page)
