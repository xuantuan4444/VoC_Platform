from __future__ import annotations

import unittest

from pydantic import ValidationError

from api.schemas import FeedbackIn, IngestEnvelope


VALID = {
    "feedback_id": "test_1",
    "source": "shopee",
    "channel_type": "review",
    "timestamp": "2026-07-09T12:00:00+07:00",
    "product_category": "chăm sóc da",
    "raw_text": "Giao hàng trễ ba ngày",
    "rating": 2,
}


class ContractTests(unittest.TestCase):
    def test_accepts_single_item_list_and_envelope(self) -> None:
        self.assertEqual(len(IngestEnvelope.model_validate(VALID).feedbacks), 1)
        self.assertEqual(len(IngestEnvelope.model_validate([VALID]).feedbacks), 1)
        self.assertEqual(len(IngestEnvelope.model_validate({"feedbacks": [VALID]}).feedbacks), 1)

    def test_rejects_unknown_source_category_and_naive_timestamp(self) -> None:
        for patch in [
            {"source": "unknown"},
            {"product_category": "nhãn tự phát"},
            {"timestamp": "2026-07-09T12:00:00"},
        ]:
            with self.subTest(patch=patch), self.assertRaises(ValidationError):
                FeedbackIn.model_validate(VALID | patch)

    def test_requires_text_or_transcript(self) -> None:
        with self.assertRaises(ValidationError):
            FeedbackIn.model_validate(VALID | {"raw_text": None})


if __name__ == "__main__":
    unittest.main()
