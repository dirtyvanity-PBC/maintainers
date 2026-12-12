#!/usr/bin/env python3
"""Triage for the requests repo (John, 2026-12-12: "do we ensure we don't get spammed but also don't ignore good
people"). Standard library only; reads the event file, never interpolates what a requester typed into a shell.

  triage.py opened   on a new issue: confirm it, and flag (never close) a likely spam request for a person's look
  triage.py overdue  hourly: label every open request past, or near, its promised time

Stop, pause and problem requests skip the spam check: honoring a false request for less costs little.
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
NEVER_FILTERED = {"stop", "pause", "problem"}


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


def confirmation(k, now):
    by = lambda h: (now + dt.timedelta(hours=h)).astimezone(CT).strftime("%-I:%M %p CT on %b %-d")
    return {
        "stop": f"Received. No new pull requests, comments or issue claims will go to this project, for good. This is in effect by {by(1)}, and this issue will say when it is.",
        "pause": f"Received. Nothing new will go to this project until the date given (30 days if none). This is in effect by {by(1)}, and this issue will say when it is.",
        "problem": f"Received. The project is paused while a person reads this, by {by(24)}. The answer will be here.",
        "fix": f"Received. The issue goes through the usual checks, and the answer (a pull request, or a no with the reason) will be here by {by(48)}.",
        "site": f"Received. This will be done by {by(24)}, and this issue will say what changed.",
        "contact": f"Received. A reply will be here by {by(48)}.",
    }.get(k, "Received. A reply will be here within two days.")


def opened(now):
    issue = json.load(open(os.environ["GITHUB_EVENT_PATH"]))["issue"]
    n, labels, login = issue["number"], [l["name"] for l in issue["labels"]], issue["user"]["login"]
    k = kind(labels)
    call("POST", f"/repos/{REPO}/issues/{n}/comments", {"body": confirmation(k, now)})
    if k in NEVER_FILTERED:
        return
    user = call("GET", f"/users/{login}")
    created = dt.datetime.fromisoformat(user["created_at"].replace("Z", "+00:00")) if user.get("created_at") else None
    since = (now - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    mine = call("GET", f"/repos/{REPO}/issues?creator={login}&state=all&since={since}&per_page=50") or []
    titles = {(i.get("title") or "").strip().lower() for i in mine if i["number"] != n}
    signs = spam_signs(issue, created, titles, now)
    if signs:  # hidden from the queue, never closed: a person looks, and a real request still gets its answer
        call("POST", f"/repos/{REPO}/issues/{n}/labels", {"labels": ["needs-look"]})


def due(issue):
    k = kind([l["name"] for l in issue["labels"]])
    hours = PROMISE[k][0] if k else 48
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
