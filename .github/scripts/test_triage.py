import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import triage  # noqa: E402

NOW = dt.datetime(2026, 12, 12, 18, tzinfo=dt.timezone.utc)


class Spam(unittest.TestCase):
    def test_a_plain_request_from_an_old_account_passes(self):
        issue = dict(title="Contact: a question", body="How do you pick which issues to work on? Curious about the gates.")
        self.assertEqual(triage.spam_signs(issue, NOW - dt.timedelta(days=900), set(), NOW), [])

    def test_new_account_link_dump_and_duplicates_are_flagged(self):
        issue = dict(title="Contact: buy", body="http://a.x http://b.x http://c.x cheap")
        signs = triage.spam_signs(issue, NOW - dt.timedelta(hours=5), {"contact: buy"}, NOW)
        self.assertEqual(len(signs), 3)

    def test_requests_that_affect_a_project_need_its_maintainer(self):
        self.assertEqual(triage.AFFECTS, {"stop", "pause", "fix", "problem"})


class Overdue(unittest.TestCase):
    def issue(self, label, hours_ago, *more):
        return dict(labels=[dict(name=label)] + [dict(name=m) for m in more],
                    created_at=(NOW - dt.timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"))

    def test_states(self):
        self.assertIsNone(triage.overdue_state(self.issue("contact", 10), NOW))
        self.assertEqual(triage.overdue_state(self.issue("contact", 40), NOW), "due-soon")
        self.assertEqual(triage.overdue_state(self.issue("stop", 2), NOW), "overdue")
        self.assertIsNone(triage.overdue_state(self.issue("stop", 2, "answered"), NOW))
        # A stop or pause we couldn't verify keeps its hour: a real maintainer must not wait two days to be heard
        # (nunit/*, 2026-12-25). Other unverified requests keep two days.
        self.assertEqual(triage.overdue_state(self.issue("stop", 2, "unverified"), NOW), "overdue")
        self.assertEqual(triage.overdue_state(self.issue("pause", 2, "unverified"), NOW), "overdue")
        self.assertIsNone(triage.overdue_state(self.issue("stop", 0.5, "unverified"), NOW))
        self.assertIsNone(triage.overdue_state(self.issue("fix", 30, "unverified"), NOW))
        self.assertIsNone(triage.overdue_state(self.issue("problem", 30, "unverified"), NOW))

    def test_confirmation_names_the_promise(self):
        self.assertIn("A reply will be here by", triage.confirmation("contact", NOW))
        self.assertIn("in effect by", triage.confirmation("stop", NOW))


class Verify(unittest.TestCase):
    def test_project_is_read_from_the_form(self):
        self.assertEqual(triage.project("### Project\n\nacme/widgets\n\n### Open pull requests"), "acme/widgets")
        self.assertIsNone(triage.project("nothing"))
        self.assertEqual(triage.project("### Issue\n\nhttps://github.com/acme/widgets/issues/4"), "acme/widgets")

    def fake(self, assoc=None, merger=None):
        def get(path):
            if "author:" in path:
                return {"items": [{"author_association": assoc}]} if assoc else {"items": []}
            if "commenter:" in path:
                return {"items": []}
            if "is:merged" in path:
                return {"items": [{"number": 5}]}
            if path.endswith("/pulls/5"):
                return {"merged_by": {"login": merger}} if merger else {}
            return {}
        return get

    def test_a_rando_is_unverified_and_nothing_takes_effect(self):
        self.assertEqual(triage.maintainer_signs("rando", "acme/widgets", self.fake(assoc="NONE")), [])
        for k in ("stop", "pause", "fix", "problem"):
            text = triage.confirmation(k, NOW, verified=False)
            self.assertIn("not in effect.", text)
            self.assertNotIn("in effect by", text)
            self.assertNotIn("takes no effect", text)
            self.assertIn("A person reads it", text)      # what the README already says, and no more
            self.assertNotIn(" CT ", text)                # no time is promised

    # nunit/*, 2026-12-25 (forge 719): a member of the organization asked us to stop at every repository and was told
    # 14 seconds later that the request "takes no effect". GitHub refuses a search for `repo:nunit/*`.
    ORG_FORM = "### Project\n\nnunit/*\n\n### Open pull requests"

    def org(self, assoc=None, comment=None, refuse=()):
        asked = []

        def get(path):
            asked.append(path)
            if any(word in path for word in refuse) or "repo:nunit/*" in path:
                raise OSError("HTTP Error 422: Validation Failed")
            if "author:" in path:
                return {"items": [{"author_association": assoc}]} if assoc else {"items": []}
            if "commenter:" in path:
                return {"items": [{"comments_url": "https://api.github.com/repos/nunit/nunit/issues/9/comments"}]}
            if path.startswith("/repos/nunit/nunit/issues/9/comments"):
                return [{"user": {"login": "OsirisTerje"}, "author_association": comment}] if comment else []
            return {}
        return get, asked

    def test_every_repository_of_an_owner_is_a_project(self):
        self.assertEqual(triage.project(self.ORG_FORM), "nunit/*")
        self.assertIsNone(triage.project("### Project\n\nnunit/* and more\n"))
        self.assertIsNone(triage.project("### Project\n\n*/*\n"))

    def test_an_organization_member_is_verified_for_all_its_repositories(self):
        get, asked = self.org(assoc="MEMBER")
        self.assertEqual(triage.verdict("OsirisTerje", "nunit/*", get), (["verified-maintainer"], True))
        self.assertTrue(all("repo:nunit/*" not in p for p in asked))
        self.assertTrue(any("org:nunit+author:OsirisTerje" in p for p in asked))
        get, _ = self.org(comment="OWNER")
        self.assertEqual(triage.verdict("OsirisTerje", "nunit/*", get)[1], True)
        self.assertEqual(triage.verdict("nunit", "nunit/*", lambda path: self.fail("the owner needs no search")),
                         (["verified-maintainer"], True))

    def test_a_stranger_or_a_one_repository_collaborator_is_not_verified_for_an_organization(self):
        for assoc, comment in ((None, None), ("NONE", "CONTRIBUTOR"), ("COLLABORATOR", "COLLABORATOR")):
            get, asked = self.org(assoc=assoc, comment=comment)
            self.assertEqual(triage.verdict("someone", "nunit/*", get), (["unverified", "needs-look"], False))
            self.assertTrue(all("is:merged" not in p for p in asked))   # a merge in one repository proves nothing here
        self.assertEqual(triage.verdict("someone", None, lambda path: self.fail("no project, no search")),
                         (["unverified", "needs-look"], False))

    def test_a_personal_account_with_many_repositories_is_searched_as_a_user(self):
        get, asked = self.org(assoc="OWNER", refuse=("org:",))
        self.assertEqual(triage.verdict("helper", "someone/*", get)[1], True)
        self.assertTrue(any("user:someone+author:helper" in p for p in asked))

    def test_a_check_that_fails_is_not_reported_as_a_refusal(self):
        get, _ = self.org(assoc="MEMBER", refuse=("/search/",))
        labels, verified = triage.verdict("OsirisTerje", "nunit/*", get)
        self.assertEqual((labels, verified), (["needs-look"], None))    # no `unverified`: we found nothing out
        for k in ("stop", "pause", "fix", "problem"):
            text = triage.confirmation(k, NOW, verified)
            self.assertIn("fault on our side", text)
            self.assertNotIn("couldn't confirm", text)
            self.assertNotIn("in effect by", text)
            self.assertNotIn(" CT ", text)                # no time is promised
        failing = lambda path: (_ for _ in ()).throw(OSError("HTTP Error 503"))
        self.assertEqual(triage.verdict("m", "acme/widgets", failing), (["needs-look"], None))

    # John, 2026-12-25 (his card on forge 719): a stop or pause we couldn't verify holds work at once.
    def held_by(self, count=0, fail=False, labels=("stop",), first=1):
        """The account's open issues: `count` of them numbered from `first`, each with `labels`."""
        def get(path):
            self.assertIn("creator=someone&state=open", path)
            if fail:
                raise OSError("HTTP Error 503")
            return [{"number": first + i, "labels": [{"name": l} for l in labels]} for i in range(count)] \
                + [{"number": 2, "labels": [{"name": "stop"}], "pull_request": {}}]
        return get

    def test_a_burst_filed_in_one_minute_is_still_limited(self):
        # Review, 2026-12-25: counting the `held` label let five requests filed together all count zero. The count
        # is by issue number and the form's own label, which no run has to add first.
        burst = self.held_by(5, first=20)   # issues 20 to 24, none labeled held or unverified yet
        got = [triage.hold("stop", n, "someone", "acme/widgets", False, burst) for n in range(20, 25)]
        self.assertEqual(got, [True, True, True, False, False])
        # a verified request, another kind of request and a later one don't count against the account
        self.assertTrue(triage.hold("stop", 50, "someone", "a/b", False, self.held_by(5, labels=("stop", "verified-maintainer"))))
        self.assertTrue(triage.hold("stop", 50, "someone", "a/b", False, self.held_by(5, labels=("fix", "unverified"))))
        self.assertTrue(triage.hold("stop", 50, "someone", "a/b", False, self.held_by(5, first=51)))
        self.assertFalse(triage.hold("stop", 50, "someone", "a/b", False, self.held_by(3, labels=("pause",))))

    def test_one_account_holds_one_whole_owner_at_most(self):
        def mine(*projects):
            return lambda path: [{"number": 30 + i, "labels": [{"name": "stop"}],
                                  "body": f"### Project\n\n{p}\n\n### Open pull requests"}
                                 for i, p in enumerate(projects)]
        self.assertTrue(triage.hold("stop", 50, "someone", "nunit/*", False, mine()))
        self.assertTrue(triage.hold("stop", 50, "someone", "nunit/*", False, mine("acme/widgets", "acme/gadgets")))
        self.assertFalse(triage.hold("stop", 50, "someone", "nunit/*", False, mine("acme/*")))
        self.assertFalse(triage.hold("pause", 50, "someone", "nunit/*", None, mine("acme/widgets", "other/*")))
        self.assertTrue(triage.hold("stop", 50, "someone", "nunit/docs", False, mine("acme/*")))   # one repo: the three
        self.assertFalse(triage.hold("stop", 50, "someone", "nunit/docs", False, mine("a/*", "b/c", "d/e")))

    def test_an_unverified_stop_or_pause_holds_at_once(self):
        for k in ("stop", "pause"):
            for verified in (False, None):
                self.assertTrue(triage.hold(k, 9, "someone", "acme/widgets", verified, self.held_by(2)))
                text = triage.confirmation(k, NOW, verified, held=True)
                self.assertIn("Nothing new will go to this project while a person checks", text)
                self.assertIn("The hold is in effect by 1:00 PM CT", text)
                self.assertIn("If it doesn't, this issue will say so and the hold ends", text)
                self.assertNotIn("for good", text)          # a hold, not the stop itself
                self.assertNotIn("not in effect", text)
        self.assertIn("couldn't confirm", triage.confirmation("stop", NOW, False, held=True))
        self.assertIn("fault on our side", triage.confirmation("stop", NOW, None, held=True))
        self.assertNotIn("couldn't confirm", triage.confirmation("stop", NOW, None, held=True))
        self.assertTrue(triage.hold("stop", 9, "someone", "nunit/*", False, self.held_by(0)))

    def test_what_is_never_held(self):
        no = lambda *a: self.fail("nothing to count")
        self.assertFalse(triage.hold("stop", 9, "someone", "acme/widgets", True, no))       # verified: the real path
        self.assertFalse(triage.hold("stop", 9, "someone", None, False, no))                # no project named
        for k in ("fix", "problem", "site", "contact"):                                  # only stop and pause
            self.assertFalse(triage.hold(k, 9, "someone", "acme/widgets", False, no))
            self.assertNotIn("hold", triage.confirmation(k, NOW, False, held=True))
        # one account can't hold project after project, and a count we couldn't read promises nothing
        self.assertFalse(triage.hold("stop", 9, "someone", "acme/widgets", False, self.held_by(triage.HOLD_LIMIT)))
        self.assertFalse(triage.hold("pause", 9, "someone", "acme/widgets", None, self.held_by(fail=True)))
        self.assertIn("not in effect", triage.confirmation("stop", NOW, False, held=False))
        self.assertIn("in effect by", triage.confirmation("stop", NOW, True, held=True))  # verified wording wins
        self.assertIn("for good", triage.confirmation("stop", NOW, True, held=True))

    def test_owner_member_or_merger_is_verified(self):
        self.assertTrue(triage.maintainer_signs("acme", "acme/widgets", self.fake()))
        self.assertTrue(triage.maintainer_signs("m", "acme/widgets", self.fake(assoc="MEMBER")))
        self.assertTrue(triage.maintainer_signs("m", "acme/widgets", self.fake(merger="m")))


if __name__ == "__main__":
    unittest.main()
