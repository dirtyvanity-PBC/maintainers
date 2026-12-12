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
        self.assertIsNone(triage.overdue_state(self.issue("stop", 2, "unverified"), NOW))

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
            self.assertIn("takes no effect", text)
            self.assertNotIn("in effect by", text)

    def test_owner_member_or_merger_is_verified(self):
        self.assertTrue(triage.maintainer_signs("acme", "acme/widgets", self.fake()))
        self.assertTrue(triage.maintainer_signs("m", "acme/widgets", self.fake(assoc="MEMBER")))
        self.assertTrue(triage.maintainer_signs("m", "acme/widgets", self.fake(merger="m")))


if __name__ == "__main__":
    unittest.main()
