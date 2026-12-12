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

    def test_stop_pause_problem_skip_the_filter(self):
        self.assertEqual(triage.NEVER_FILTERED, {"stop", "pause", "problem"})


class Overdue(unittest.TestCase):
    def issue(self, label, hours_ago, *more):
        return dict(labels=[dict(name=label)] + [dict(name=m) for m in more],
                    created_at=(NOW - dt.timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"))

    def test_states(self):
        self.assertIsNone(triage.overdue_state(self.issue("contact", 10), NOW))
        self.assertEqual(triage.overdue_state(self.issue("contact", 40), NOW), "due-soon")
        self.assertEqual(triage.overdue_state(self.issue("stop", 2), NOW), "overdue")
        self.assertIsNone(triage.overdue_state(self.issue("stop", 2, "answered"), NOW))

    def test_confirmation_names_the_promise(self):
        self.assertIn("A reply will be here by", triage.confirmation("contact", NOW))
        self.assertIn("in effect by", triage.confirmation("stop", NOW))


if __name__ == "__main__":
    unittest.main()
