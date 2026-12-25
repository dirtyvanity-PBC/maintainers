#!/usr/bin/env python3
"""Triage for the requests repo (John, 2026-12-12: "do we ensure we don't get spammed but also don't ignore good
people"). Standard library only; reads the event file, never interpolates what a requester typed into a shell.

  triage.py opened   on a new issue: confirm it, and flag (never close) a likely spam request for a person's look
  triage.py overdue  hourly: label every open request past, or near, its promised time

Only a real maintainer of a project can do anything that affects it (John, 2026-12-12: "could any rando pause any
body elses?", then "need real maintainer to do anything that affects us"). For stop, pause, fix and problem
requests, public GitHub data must show the filer maintains that repo, or for `owner/*` belongs to that owner's
organization (`maintainer_signs`). From anyone else the request is not in effect, and it is flagged `needs-look` so a
person reads it in case we failed to recognize a real maintainer (the hourly check marks a stop or pause overdue
after its hour). The replies promise no time: only what the README already says. A check that
could not run is never reported as a refusal. A stop or a pause we couldn't verify still holds our work at once (the
label `held`, which oss-contributions' `tools/maintainers.py` turns into a hold row), for at most HOLD_LIMIT projects
an account; it stands only if the check confirms a maintainer asked (John, 2026-12-25). Nothing is posted in the target project to ask.
A flag only adds the label `needs-look`; nothing here closes an issue. Answered requests carry `answered`.
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.request

API = "https://api.github.com"
REPO = os.environ.get("GITHUB_REPOSITORY", "dirtyvanity-PBC/maintainers")
CT = dt.timezone(dt.timedelta(hours=-6))
# label: (hours promised, the words the confirmation uses)
PROMISE = {"stop": (1, "in effect"), "pause": (1, "in effect"), "problem": (24, "read by a person"),
           "site": (24, "done"), "fix": (48, "answered"), "contact": (48, "answered")}


def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                                          "Accept": "application/vnd.github+json", "User-Agent": "triage"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"null")


def kind(labels):
    return next((l for l in labels if l in PROMISE), None)


def spam_signs(issue, author_created, recent_titles, now):
    """Reasons a request looks like spam; [] when it doesn't. Signs, not verdicts: a person decides."""
    body, out = issue.get("body") or "", []
    if author_created and (now - author_created) < dt.timedelta(days=3):
        out.append("account under 3 days old")
    words = re.findall(r"[A-Za-z]{2,}", re.sub(r"https?://\S+", " ", body))
    links = len(re.findall(r"https?://", body))
    if links >= 3 and len(words) < 15 * links:
        out.append(f"{links} links and little text")
    if (issue.get("title") or "").strip().lower() in recent_titles:
        out.append("same title as another request from this account in the last day")
    return out


ROLES = {"OWNER", "MEMBER", "COLLABORATOR"}
# For every repository of an owner (`owner/*`): COLLABORATOR is per repository, so it says nothing about the rest.
ORG_ROLES = {"OWNER", "MEMBER"}


AFFECTS = {"stop", "pause", "fix", "problem"}


def project(body):
    """The project a request is about: the Project field, as owner/name or owner/* for every repository of an
    owner (the form offers both), else the first github.com link's repo; or None."""
    m = re.search(r"###\s*Project\s*\n+\s*([A-Za-z0-9_.-]+/(?:[A-Za-z0-9_.-]+|\*))\s*$", body or "", re.M)
    if m:
        return m.group(1)
    m = re.search(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", body or "")
    return m.group(1) if m else None


def maintainer_signs(login, repo, get):
    """Public evidence that `login` has write access to `repo`: they own it, GitHub marks their issues or comments
    there OWNER, MEMBER or COLLABORATOR, or they merged a pull request there. For `owner/*` the search covers every
    repository of that owner and only OWNER or MEMBER counts (nunit/*, 2026-12-25: a member of the organization was
    refused because GitHub rejects a search for `repo:nunit/*`). [] means we looked and found nothing. A search
    that fails raises: the caller must not report "couldn't look" as "found nothing"."""
    owner, name = repo.split("/")
    if login.lower() == owner.lower():
        return ["owns the repository"]
    everywhere = name == "*"
    where, roles = (f"org:{owner}", ORG_ROLES) if everywhere else (f"repo:{repo}", ROLES)
    out = []
    try:
        found = get(f"/search/issues?q={where}+commenter:{login}&per_page=20") or {}
    except Exception:
        if not everywhere:
            raise
        where = f"user:{owner}"   # the owner is a person's account, not an organization
        found = get(f"/search/issues?q={where}+commenter:{login}&per_page=20") or {}
    found2 = get(f"/search/issues?q={where}+author:{login}&per_page=20") or {}
    if any(i.get("author_association") in roles for i in found2.get("items", [])):
        out.append("GitHub marks their issues there as a maintainer's")
    for i in found.get("items", [])[:5]:
        comments = get(i["comments_url"].replace("https://api.github.com", "") + "?per_page=100") or []
        if any(c["user"]["login"].lower() == login.lower() and c.get("author_association") in roles for c in comments):
            out.append("GitHub marks their comments there as a maintainer's")
            break
    if everywhere:   # who merged what is per repository, and says nothing about the owner's other repositories
        return out
    merged = get(f"/search/issues?q=repo:{repo}+is:pr+is:merged&sort=updated&per_page=30") or {}
    for i in merged.get("items", [])[:30]:
        pr = get(f"/repos/{repo}/pulls/{i['number']}") or {}
        if ((pr.get("merged_by") or {}).get("login") or "").lower() == login.lower():
            out.append("they merged a pull request there")
            break
    return out


def look_hours(k):
    """Hours until a person has looked at a request we couldn't verify by ourselves. A stop or a pause keeps its own
    promise: a real maintainer we failed to recognize must not wait two days to be heard."""
    return PROMISE[k][0] if k in ("stop", "pause") else 48


HOLDS = {"stop", "pause"}   # held at once while a person checks, when we couldn't verify the filer
HOLD_LIMIT = 3              # open unverified holds one account may have: past it, nothing is held


def confirmation(k, now, verified=True, held=False):
    """The reply to a new request. verified: True, False (we looked and found no sign that the filer maintains the
    project) or None (the check itself failed, which says nothing about the filer). held: an unverified stop or
    pause that holds our work at once while a person checks (the label `held`; John, 2026-12-25)."""
    by = lambda h: (now + dt.timedelta(hours=h)).astimezone(CT).strftime("%-I:%M %p CT on %b %-d")
    if k in HOLDS and held and not verified:
        why = ("Our automatic check that this account maintains the project didn't complete. That is a fault on our "
               "side, not a finding about you." if verified is None else
               "We couldn't confirm from public GitHub data that this account maintains the project, and only a "
               "project's own maintainers can stop, pause or direct our work there.")
        return (f"Received. Nothing new will go to this project while a person checks that this account maintains "
                f"it. The hold is in effect by {by(PROMISE[k][0])}. {why} If the check confirms it, your request "
                "stands as asked. If it doesn't, this issue will say so and the hold ends. A comment here saying how "
                "you maintain the project (a link to a pull request you merged, for example) helps.")
    if k in AFFECTS and verified is None:
        return ("Received. Our automatic check that this account maintains the project didn't complete. That is a "
                "fault on our side, not a finding about you. This request is labeled for a person's look.")
    if k in AFFECTS and not verified:
        return ("Thank you. We couldn't confirm from public GitHub data that this account maintains the project, and "
                "only a project's own maintainers can stop, pause or direct our work there. So this request is not "
                "in effect. A person reads it in case we failed to recognize a maintainer. If you maintain the "
                "project, a comment here saying how (a link to a pull request you merged, for example) helps.")
    return {
        "stop": f"Received. No new pull requests, comments or issue claims will go to this project, for good. This is in effect by {by(1)}, and this issue will say when it is.",
        "pause": f"Received. Nothing new will go to this project until the date given (30 days if none). This is in effect by {by(1)}, and this issue will say when it is.",
        "problem": f"Received. The project is paused while a person reads this, by {by(24)}. The answer will be here.",
        "fix": f"Received. The issue goes through the usual checks, and the answer (a pull request, or a no with the reason) will be here by {by(48)}.",
        "site": f"Received. This will be done by {by(24)}, and this issue will say what changed.",
        "contact": f"Received. A reply will be here by {by(48)}.",
    }.get(k, "Received. A reply will be here within two days.")


def verdict(login, repo, get):
    """(labels, verified) for a request that affects a project. Verified only on a sign. No project named, or no
    sign found: unverified, and a person looks. A check that failed is not a finding: no `unverified` label, a
    person looks, and the reply says the fault is ours."""
    if not repo:
        return ["unverified", "needs-look"], False
    try:
        signs = maintainer_signs(login, repo, get)
    except Exception:
        return ["needs-look"], None
    return (["verified-maintainer"], True) if signs else (["unverified", "needs-look"], False)


def hold(k, n, login, repo, verified, get):
    """True when an unverified stop or pause holds our work at once: a project is named, and fewer than HOLD_LIMIT
    of the account's open stop and pause requests with a lower number are unverified. One account can't hold project
    after project. Earlier requests are counted by number and by the form's own label, which is there from creation,
    not by `held`: that label arrives seconds later, so a burst filed in one minute would each have counted none.
    Of those, only one may name a whole owner (`owner/*`).
    A count we couldn't read holds nothing, because the reply must not promise a hold that the limit would refuse."""
    if k not in HOLDS or verified or not repo:
        return False
    try:
        mine = get(f"/repos/{REPO}/issues?creator={login}&state=open&per_page=100") or []
    except Exception:
        return False
    names = lambda i: {l["name"] for l in i.get("labels", [])}
    before = [i for i in mine if "pull_request" not in i and i["number"] < n and names(i) & HOLDS
              and "verified-maintainer" not in names(i)]
    # one whole owner at most (Hazel, forge 719): `owner/*` reaches every repository there on an unverified word
    if repo.endswith("/*") and any((project(i.get("body")) or "").endswith("/*") for i in before):
        return False
    return len(before) < HOLD_LIMIT


def opened(now):
    issue = json.load(open(os.environ["GITHUB_EVENT_PATH"]))["issue"]
    n, labels, login = issue["number"], [l["name"] for l in issue["labels"]], issue["user"]["login"]
    k = kind(labels)
    if k in AFFECTS:
        get, repo = (lambda path: call("GET", path)), project(issue.get("body"))
        labels, verified = verdict(login, repo, get)
        held = hold(k, n, login, repo, verified, get)
        call("POST", f"/repos/{REPO}/issues/{n}/labels", {"labels": labels + (["held"] if held else [])})
        call("POST", f"/repos/{REPO}/issues/{n}/comments", {"body": confirmation(k, now, verified, held)})
        return
    call("POST", f"/repos/{REPO}/issues/{n}/comments", {"body": confirmation(k, now)})
    user = call("GET", f"/users/{login}")
    created = dt.datetime.fromisoformat(user["created_at"].replace("Z", "+00:00")) if user.get("created_at") else None
    since = (now - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    mine = call("GET", f"/repos/{REPO}/issues?creator={login}&state=all&since={since}&per_page=50") or []
    titles = {(i.get("title") or "").strip().lower() for i in mine if i["number"] != n}
    signs = spam_signs(issue, created, titles, now)
    if signs:  # hidden from the queue, never closed: a person looks, and a real request still gets its answer
        call("POST", f"/repos/{REPO}/issues/{n}/labels", {"labels": ["needs-look"]})


def due(issue):
    names = [l["name"] for l in issue["labels"]]
    k = kind(names)
    # a request we couldn't verify gets a person's look: within the stop or pause promise, else two days
    hours = look_hours(k) if "unverified" in names else (PROMISE[k][0] if k else 48)
    return dt.datetime.fromisoformat(issue["created_at"].replace("Z", "+00:00")) + dt.timedelta(hours=hours), hours


def overdue_state(issue, now):
    """'overdue' past the promise, 'due-soon' in its last quarter, None otherwise. Answered requests are done."""
    labels = {l["name"] for l in issue["labels"]}
    if "answered" in labels or issue.get("pull_request"):
        return None
    when, hours = due(issue)
    if now >= when:
        return "overdue"
    if now >= when - dt.timedelta(hours=hours / 4):
        return "due-soon"
    return None


def overdue(now):
    for issue in call("GET", f"/repos/{REPO}/issues?state=open&per_page=100") or []:
        state, labels = overdue_state(issue, now), {l["name"] for l in issue["labels"]}
        if state and state not in labels:
            call("POST", f"/repos/{REPO}/issues/{issue['number']}/labels", {"labels": [state]})
            print(f"#{issue['number']} {state}")


if __name__ == "__main__":
    now = dt.datetime.now(dt.timezone.utc)
    {"opened": opened, "overdue": overdue}[sys.argv[1]](now)
