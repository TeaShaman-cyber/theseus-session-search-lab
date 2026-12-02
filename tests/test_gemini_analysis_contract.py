"""Characterize Gemini activity classification and attachment provenance."""
import pathlib
import tempfile
import unittest

from session_search.google_gemini_activity import _analyze_takeout_bytes
from test_google_gemini_activity import activity_card, feedback_card, write_takeout, GEMINI_MEMBER

TIME = "21 нояб. 2026 г., 16:28:40 CET"


class GeminiAnalysisContract(unittest.TestCase):
    def analyze(self, cards, extras=None):
        with tempfile.TemporaryDirectory() as td:
            p = write_takeout(pathlib.Path(td) / "source.tgz",
                              gemini_html="".join(cards), extra_members=extras)
            return _analyze_takeout_bytes(p.read_bytes())

    def test_activity_classification_and_provider_timestamp_precedence(self):
        def card(user, timestamp=TIME, answer="answer"):
            return activity_card(user=user, answer=answer, timestamp=timestamp, app_ids=["a"])
        result = self.analyze([
            feedback_card(TIME),
            '<div class="outer-cell"></div>',
            card("no timestamp", "unknown"),
            card(""),
            card("valid", answer=TIME),
        ])
        self.assertEqual((result.gemini_activity_cards, result.other_activity_cards,
                          result.unsupported_prompt_cards, len(result.prompt_cards)), (5, 3, 1, 1))
        self.assertEqual(result.prompt_cards[0].card_index, 4)
        self.assertEqual(result.prompt_cards[0].timestamp_raw, TIME)
        self.assertEqual(result.prompt_cards[0].assistant_text, TIME)

    def test_attachment_resolution_exact_unique_fold_ambiguous_and_duplicates(self):
        base = str(pathlib.PurePosixPath(GEMINI_MEMBER).parent)
        refs = ["a.txt", "A.TXT", "b.txt", "c.txt", "b.txt", "#local",
                "https://example.invalid/synthetic"]
        result = self.analyze([activity_card(user="question", answer="answer",
                                             timestamp=TIME, app_ids=["a"],
                                             attachment_hrefs=refs)],
                              {base + "/a.txt": b"a", base + "/A.TXT": b"A",
                               base + "/B.TXT": b"b", base + "/C.txt": b"c",
                               base + "/C.TXT": b"C"})
        actual = result.prompt_cards[0].attachment_refs
        self.assertEqual([x.href for x in actual], refs[:5])
        self.assertEqual([x.member_name for x in actual],
                         [base+"/a.txt", base+"/A.TXT", base+"/B.TXT", None, base+"/B.TXT"])
        self.assertEqual((result.resolved_attachment_ref_count,
                          result.unresolved_attachment_ref_count), (4, 1))
        self.assertEqual(actual[2].sha256, actual[4].sha256)

    def test_invalid_provider_timestamp_is_not_silently_discarded(self):
        with self.assertRaisesRegex(ValueError, "BLOCKED_UNSUPPORTED_GEMINI_ACTIVITY_ZONE"):
            self.analyze([activity_card(user="question", answer="answer",
                                        timestamp=TIME.replace("CET", "XYZ"), app_ids=["a"])])
