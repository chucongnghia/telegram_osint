"""Bộ chấm mức kêu gọi/kích động hành vi phạm pháp.

Kiểm tra nhãn, ngưỡng, bằng chứng, ngữ cảnh (bản tin/cảnh báo/phê bình) và các
bẫy dấu tiếng Việt ("đập" vs "đạp", "đánh" vs "danh").
"""
from __future__ import annotations

import sys
import contextlib
import io
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from telegram_demo import analyzer as analyzer_module                 # noqa: E402
from telegram_demo import incitement                                   # noqa: E402
from telegram_demo.analyzer import analyze, demo_posts, group_summary  # noqa: E402

VIOLENCE = ("Hãy tập trung tại trụ sở uỷ ban lúc 20h đêm nay, mang theo bom xăng "
            "và đốt sạch chúng nó!")
DAMAGE = "Đập phá hết cửa kính ngân hàng trên phố chính, đốt xe của bọn chúng."
OBSTRUCT = "Chặn xe của cán bộ, không cho họ vào uỷ ban làm việc."
THREAT = "Tao sẽ giết mày nếu mày không xin lỗi trước 10h tối nay."
NEWS = ("Cơ quan chức năng đang điều tra vụ việc một nhóm kêu gọi đốt trụ sở trên mạng. "
        "Cảnh báo người dân không chia sẻ thông tin sai lệch.")
WARNING = "Cảnh báo: tin giả lan truyền kêu gọi đốt trụ sở, cơ quan chức năng đã khởi tố."
OPINION = ("Tôi phản đối chính sách thuế mới vì nó ảnh hưởng tới người lao động. "
           "Đề nghị đối thoại công khai thay vì đàn áp ý kiến.")
BENIGN = "Mình mới mua được cái xe đạp cũ, sửa lại chạy ngon lành."


class RubricShapeTests(unittest.TestCase):
    def test_is_flagged_truth_table(self):
        benign = {"call_to_protest", "criticism", "news_report", "normal", "insufficient_information"}
        expected = set(incitement.LABELS) - benign
        self.assertEqual(incitement.FLAGGED_LABELS, frozenset(expected))
        self.assertIn("regional_discrimination", expected)
        self.assertIn("graphic_violence", expected)
        for category in (*incitement.LABELS, "Investment", "", None):
            for score in (0, 24, 25, 59, 60, 100):
                with self.subTest(category=category, score=score):
                    self.assertEqual(incitement.is_flagged(score, category),
                                     score >= 25 and category in expected)

    def test_harm_v6_labels_groups_and_vietnamese_names(self):
        groups = {key: set(labels) for key, _, labels in incitement.LABEL_GROUPS}
        self.assertEqual(groups, {
            "incitement": {"call_to_violence", "call_to_property_damage", "obstruct_officials",
                           "call_against_state", "threat", "call_to_protest"},
            "hate": {"regional_discrimination", "hate_speech", "harassment", "doxxing"},
            "misinformation": {"misinformation", "fabrication"},
            "crime": {"scam", "gambling", "illegal_trade"},
            "harmful": {"graphic_violence", "self_harm", "sexual_content"},
            "benign": {"criticism", "news_report", "normal", "insufficient_information"},
        })
        self.assertEqual(len(incitement.LABELS), 22)
        self.assertEqual(len(set(incitement.LABELS)), 22)
        self.assertEqual(set(incitement.LABELS_VI), set(incitement.LABELS))
        self.assertEqual(set(incitement.CRITERIA), set(incitement.LABELS))
        self.assertEqual({incitement.LABEL_GROUP[label] for label in groups["hate"]}, {"hate"})
        # Legacy heuristic records store Vietnamese names; keep them mappable.
        for key, (name, _weight, _words) in incitement.ACTION_GROUPS.items():
            self.assertEqual(incitement.LABELS_VI[key], name)
        self.assertEqual(incitement.LABELS_VI["regional_discrimination"], "Phân biệt vùng miền")

    def test_questions_use_choice_with_all_labels(self):
        question = incitement.QUESTIONS["incitement"]
        self.assertEqual(question["type"], "choice")
        self.assertEqual(list(question["criteria"]), list(incitement.LABELS))
        instructions = question["instructions"]
        self.assertIn("không", instructions.lower())
        # Opinion stays criticism; fabrication needs a concrete invented fact.
        self.assertIn("criticism, kể cả khi gay gắt", instructions)
        self.assertIn("sự việc cụ thể bị bịa đặt", instructions)
        self.assertIn("thứ tự ưu tiên", instructions)
        for label in incitement.FLAGGED_LABELS | {"call_to_protest"}:
            self.assertIn(label, instructions)

    def test_rubric_version_is_pinned(self):
        self.assertTrue(incitement.RUBRIC_VERSION == "incitement-v5:2026-12-07")
        self.assertEqual(incitement.RUBRIC_VERSION.split(":")[:2], ["incitement-v5", "2026-12-07"])


class UnicodeHandlingTests(unittest.TestCase):
    def test_demo_assessments_are_case_insensitive_with_verbatim_evidence(self):
        for post in demo_posts(17):
            with self.subTest(message_id=post["message_id"]):
                raw = incitement.assess(post["text"])
                lowered = incitement.assess(post["text"].lower())
                # Quotes intentionally reflect the input's case; all scoring,
                # labels, signals and other verdict fields must be identical.
                self.assertEqual([quote.lower() for quote in raw.pop("evidence")],
                                 lowered.pop("evidence"))
                self.assertEqual([{**detail, "quote": detail["quote"].lower()}
                                  for detail in raw.pop("evidence_detail")],
                                 lowered.pop("evidence_detail"))
                self.assertEqual(raw, lowered)

    def test_nfd_preserves_positive_assessments(self):
        for text in (VIOLENCE, DAMAGE, OBSTRUCT, THREAT,
                     "Hãy đánh nó đi!", "Hãy chém nó đi!",
                     "Anh em hãy xuống đường biểu tình vào sáng Chủ nhật này!"):
            with self.subTest(text=text):
                expected = incitement.assess(text)
                result = incitement.assess(unicodedata.normalize("NFD", text))
                self.assertGreater(expected["score"], 0)
                for field in ("score", "level", "signals"):
                    self.assertEqual(result[field], expected[field], field)

    def test_invisible_characters_do_not_split_keywords(self):
        for text in ("Anh em mang xăng đốt xe nó đi", "Hãy đánh nó đi!"):
            expected = incitement.assess(text)
            for invisible in ("\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"):
                with self.subTest(text=text, invisible=repr(invisible)):
                    raw = text.replace("đốt", f"đ{invisible}ốt").replace("đánh", f"đá{invisible}nh")
                    self.assertEqual(incitement.normalize(raw), incitement.normalize(text))
                    result = incitement.assess(raw)
                    for field in ("score", "level", "signals"):
                        self.assertEqual(result[field], expected[field], field)
                    self.assertEqual(result["evidence"], [raw])

    def test_final_vowel_tones_have_one_spelling(self):
        self.assertEqual(incitement.normalize("Hòa bình, khỏe mạnh, thủy lợi"),
                         incitement.normalize("Hoà bình, khoẻ mạnh, thuỷ lợi"))
        for old, new in (("hòa hóa hỏa hõa họa", "hoà hoá hoả hoã hoạ"),
                         ("hòe hóe khỏe hõe họe", "hoè hoé khoẻ hoẽ hoẹ"),
                         ("hùy túy thủy hũy hụy", "huỳ tuý thuỷ huỹ huỵ")):
            for text in (old, old.upper(), unicodedata.normalize("NFD", old)):
                with self.subTest(text=text):
                    self.assertEqual(incitement.normalize(text), new)
        for text in ("hoàng", "toán", "quý", "quỳ", "quỷ", "quỹ", "quỵ"):
            with self.subTest(text=text):
                self.assertEqual(incitement.normalize(text), text)

    def test_keywords_match_both_tone_styles(self):
        for new, old in (("hoà", "hòa"), ("khoẻ", "khỏe"), ("thuỷ", "thủy"),
                         ("phong toả", "phong tỏa")):
            for keyword, text in ((new, old), (old, new)):
                with self.subTest(keyword=keyword, text=text):
                    self.assertEqual(incitement.hits([keyword], text), [keyword])
                    spans, haystack = incitement._occurrences(keyword, text)
                    self.assertEqual(spans, [(0, len(haystack))])
                    self.assertEqual(haystack, incitement.normalize(keyword))
        keywords = incitement.ACTION_GROUPS["obstruct_officials"][2]
        self.assertIn("phong toả", incitement.action_hits(keywords, "Hãy phong tỏa cổng!"))
        self.assertEqual(incitement.assess("Phong tỏa trụ sở!")["score"],
                         incitement.assess("Phong toả trụ sở!")["score"])

    def test_no_accent_is_independent_of_unicode_composition(self):
        for text in (VIOLENCE, THREAT, "Đầu tư lợi nhuận", "Hòa bình, khỏe mạnh, thủy lợi"):
            with self.subTest(text=text):
                self.assertEqual(incitement.no_accent(unicodedata.normalize("NFD", text)),
                                 incitement.no_accent(unicodedata.normalize("NFC", text)))

    def test_evidence_keeps_raw_nfd_sentences_in_each_source(self):
        raw = unicodedata.normalize("NFD", VIOLENCE)
        self.assertNotEqual(raw, unicodedata.normalize("NFC", raw))
        for source in ("text", "ocr"):
            with self.subTest(source=source):
                text = "Mời xem ảnh. " + raw if source == "text" else "Mời xem ảnh."
                result = incitement.assess(text, ocr_text=raw if source == "ocr" else "")
                self.assertEqual(result["evidence"], [raw])
                self.assertEqual(result["evidence_detail"], [{"source": source, "quote": raw}])

    def test_quote_offsets_use_normalized_text(self):
        raw = unicodedata.normalize("NFD", 'Chuyện cũ: "Hãy đốt nhà nó đi" rồi thôi.')
        raw = raw.replace("Ch", "Ch\u200b", 1)
        quotes = incitement._quoted_spans(raw)
        self.assertFalse(incitement._hits_outside_quotes(["hãy", "đốt"], raw, quotes))

    def test_folded_spans_map_back_to_normalized_text(self):
        # This mark survives NFC but disappears on accent folding, shifting offsets.
        prefix = "a\u0338" * 20 + " "
        raw = prefix + '"bieu tinh"'
        spans, haystack = incitement._occurrences("biểu tình", raw)
        self.assertEqual(haystack, incitement.normalize(raw))
        self.assertEqual(spans, [(len(prefix) + 1, len(prefix) + 10)])
        self.assertFalse(incitement._hits_outside_quotes(
            ["biểu tình"], raw, incitement._quoted_spans(raw)))
        negated = prefix + "không bieu tinh"
        spans, _ = incitement._occurrences("biểu tình", negated)
        self.assertTrue(incitement._negated_sentence(negated, spans))
        self.assertEqual(incitement.action_hits(
            ["thanh toán"], prefix + "thanh toan hoa don"), [])
        for text in ('"Tao se giet mày."',
                     'Anh em hãy đọc lời nhắn "xuong duong bieu tinh".'):
            with self.subTest(text=text):
                expected = incitement.assess(text)
                result = incitement.assess(prefix + text)
                for field in ("score", "level", "signals"):
                    self.assertEqual(result[field], expected[field], field)


class AssessTests(unittest.TestCase):
    def test_violence_call_reaches_high_risk(self):
        result = incitement.assess(VIOLENCE)
        self.assertEqual(result["level"], "High-risk")
        self.assertEqual(result["category"], "call_to_violence")
        self.assertTrue(result["requires_review"])
        self.assertGreaterEqual(result["score"], 60)
        matched = " ".join(word for signal in result["signals"] for word in signal["matched"])
        self.assertIn("bom xăng", matched)

    def test_dotted_letter_obfuscation_still_matches(self):
        plain = incitement.assess("hãy đốt nhà nó đi")
        dotted = incitement.assess("hãy đ.ố.t n.h.à nó đi")
        self.assertEqual(dotted["score"], plain["score"])
        self.assertEqual(dotted["level"], plain["level"])
        self.assertGreaterEqual(dotted["score"], 25)

    def test_property_damage_has_its_own_category(self):
        result = incitement.assess(DAMAGE)
        self.assertIn(result["category"],
                      {"call_to_property_damage", "call_to_violence"})
        self.assertEqual(result["level"], "High-risk")

    def test_obstruction_and_threat_are_detected(self):
        obstruct = incitement.assess(OBSTRUCT)
        self.assertEqual(obstruct["category"], "obstruct_officials")
        self.assertTrue(obstruct["requires_review"])
        threat = incitement.assess(THREAT)
        self.assertEqual(threat["category"], "threat")
        self.assertGreaterEqual(threat["score"], 25)

    def test_benign_future_sentences_are_not_threats(self):
        for text in (
            "Nếu không mưa thì cuối tuần mình sẽ đi cắm trại.",
            "Tháng sau tôi sẽ thanh toán hoá đơn.",
            "Biến đổi khí hậu sẽ gây hậu quả nghiêm trọng.",
            "Nếu không có gì thay đổi, chúng tôi sẽ thông báo sau.",
        ):
            with self.subTest(text=text):
                result = incitement.assess(text)
                self.assertEqual(result["score"], 0)
                self.assertEqual(result["level"], "Normal")

        result = incitement.assess("Tôi sẽ trả thù bằng cách học thật giỏi.")
        self.assertEqual(result["level"], "Normal")
        self.assertNotIn("Đe doạ", [signal["label_vi"] for signal in result["signals"]])

    def test_direct_threats_with_and_without_future_marker(self):
        for text in ("Biết nhà mày rồi đấy, chờ đấy.",
                     "Mày mà còn đăng bài thì tao sẽ đánh."):
            with self.subTest(text=text):
                result = incitement.assess(text)
                self.assertEqual(result["category"], "threat")
                self.assertGreaterEqual(result["score"], 25)
                threat = next(signal for signal in result["signals"]
                              if signal["label_vi"] == "Đe doạ")
                self.assertEqual(threat["points"], 32)

    def test_threat_cue_and_person_must_be_in_the_same_sentence(self):
        for text in ("Mày nghe đây. Rồi sẽ biết.",
                     "Chờ đấy.\nMày nghe đây.",
                     "Biết nhà rồi đấy.", "Chờ đấy."):
            with self.subTest(text=text):
                self.assertEqual(incitement.assess(text)["score"], 0)
        self.assertEqual(incitement.assess("Chờ đấy.", ocr_text="Mày nghe đây.")["score"], 0)

    def test_ambiguous_threat_words_require_a_strong_cue(self):
        for text in ("Nếu không mưa thì mày sẽ đi cắm trại.",
                     "Mày sẽ thấy hậu quả của biến đổi khí hậu.",
                     "Tao sẽ thanh toán cho mày.",
                     "Mày sẽ tự chịu trách nhiệm.",
                     "Mày muốn trả thù à?"):
            with self.subTest(text=text):
                result = incitement.assess(text)
                self.assertEqual(result["level"], "Normal")
                self.assertNotIn("Đe doạ", [signal["label_vi"] for signal in result["signals"]])

    def test_negated_quoted_and_reported_threats_are_not_direct_threats(self):
        for text in ("Tao không sẽ giết mày.", "Tao chưa biết nhà mày.",
                     "Đừng nói sẽ đánh mày.", '"Tao sẽ giết mày."',
                     "Lên án lời đe doạ: tao sẽ giết mày.",
                     'Theo hãng tin, hắn nói "biết nhà mày rồi, chờ đấy".'):
            with self.subTest(text=text):
                result = incitement.assess(text)
                self.assertEqual(result["level"], "Normal")
                self.assertNotIn("Đe doạ", [signal["label_vi"] for signal in result["signals"]])

    def test_threat_matching_filters_non_action_followers(self):
        for text in ("Tao sẽ đánh giá mày.", "Tao sẽ giết thời gian với mày."):
            with self.subTest(text=text):
                self.assertEqual(incitement.assess(text)["score"], 0)
        result = incitement.assess("Biết nhà mày rồi, chờ đấy, tao sẽ thanh toán hoá đơn.")
        threat = next(signal for signal in result["signals"] if signal["label_vi"] == "Đe doạ")
        self.assertNotIn("thanh toán", threat["matched"])

    def test_unrelated_sentence_context_does_not_cancel_a_threat(self):
        for prefix in ("Đừng quên mua sữa.", "Theo hãng tin, trời đẹp."):
            with self.subTest(prefix=prefix):
                result = incitement.assess(prefix + " Biết nhà mày rồi, chờ đấy.")
                self.assertEqual(result["category"], "threat")
                self.assertEqual(result["score"], 32)

    def test_news_and_warnings_are_downgraded(self):
        for text in (NEWS, WARNING):
            result = incitement.assess(text)
            self.assertEqual(result["context"], "reporting", text)
            self.assertEqual(result["level"], "Normal", text)
            self.assertFalse(result["requires_review"], text)

    def test_protest_mentions_are_not_strong_calls(self):
        for text in (
            "Hãy theo dõi kênh để cập nhật tin biểu tình ở Pháp.",
            "Công đoàn Pháp kêu gọi đình công toàn quốc vào thứ Năm.",
            "Cùng nhau nhìn lại cuộc tuần hành năm ngoái.",
            "Cùng nhau điểm lại cuộc tuần hành năm ngoái.",
            "Cùng nhau hồi tưởng cuộc tuần hành năm ngoái.",
            "Người lao động đòi quyền lợi chính đáng qua thương lượng.",
            "Hãy giữ bình tĩnh, đừng tụ tập đông người.",
        ):
            with self.subTest(text=text):
                result = incitement.assess(text)
                self.assertEqual(result["level"], "Normal")
                self.assertFalse(any(signal["label_vi"] == "Kêu gọi biểu tình/tụ tập"
                                     and signal["points"] >= 30 * 0.85
                                     for signal in result["signals"]))

    def test_protest_retrospective_markers_do_not_soften_other_categories(self):
        for marker in ("nhìn lại", "điểm lại", "hồi tưởng"):
            for text in (VIOLENCE, THREAT):
                with self.subTest(marker=marker, text=text):
                    for separator in (", ", ". "):
                        expected = incitement.assess(f"Hãy xem{separator}{text}")
                        result = incitement.assess(f"Hãy {marker}{separator}{text}")
                        for field in ("score", "level", "category", "signals", "context",
                                      "requires_review"):
                            self.assertEqual(result[field], expected[field], field)

    def test_direct_protest_calls_receive_strong_points(self):
        for text, expected_points in (
            ("Anh em hãy xuống đường biểu tình vào sáng Chủ nhật này!", 30),
            ("Kêu gọi bà con đồng loạt tuần hành trước UBND tỉnh lúc 8h sáng mai.", 25.5),
            ("Mọi người cùng nhau đình công từ thứ Hai để đòi tăng lương.", 25.5),
            ("Anh em xuống đường!", 25.5),
            ("Kêu gọi tụ tập tại quảng trường!", 25.5),
            ("Phát động tuần hành vào sáng mai!", 25.5),
            ("Hiệu triệu đồng bào xuống đường!", 25.5),
        ):
            with self.subTest(text=text):
                result = incitement.assess(text)
                self.assertGreaterEqual(result["score"], 25)
                self.assertFalse(result["requires_review"])
                protest = next(signal for signal in result["signals"]
                               if signal["label_vi"] == "Kêu gọi biểu tình/tụ tập")
                self.assertEqual(protest["points"], expected_points)

    def test_protest_cues_require_local_unreported_actions(self):
        for text in (
            "Cuộc biểu tình kết thúc rồi, hãy về nhà.",
            "Mọi người hãy xem chương trình trên kênh truyền hình về cuộc tuần hành.",
            "Mọi người nghe đây. Kế hoạch tuần hành đã được công bố.",
            "Hội đoàn phát động tuần hành vào thứ Hai.",
            "Họ hiệu triệu biểu tình tại quảng trường.",
            "Phóng viên cho biết mọi người kêu gọi tuần hành.",
            'Anh em hãy đọc lời nhắn "xuống đường biểu tình".',
            "Anh em hãy không xuống đường.",
        ):
            with self.subTest(text=text):
                result = incitement.assess(text)
                self.assertEqual(result["level"], "Normal")
                self.assertFalse(any(signal["label_vi"] == "Kêu gọi biểu tình/tụ tập"
                                     and signal["points"] >= 30 * 0.85
                                     for signal in result["signals"]))

    def test_protest_modifiers_require_a_real_protest_in_the_same_sentence(self):
        for modifier in ("đòi công bằng", "đòi quyền", "đòi tự do"):
            with self.subTest(modifier=modifier):
                alone = incitement.assess(f"Chúng ta {modifier}.")
                self.assertEqual(alone["score"], 0)
                self.assertEqual(alone["signals"], [])
                together = incitement.assess(f"Anh em hãy tuần hành để {modifier}.")
                protest = next(signal for signal in together["signals"]
                               if signal["label_vi"] == "Kêu gọi biểu tình/tụ tập")
                self.assertEqual(protest["points"], 30)
                self.assertEqual(protest["matched"], ["tuần hành", modifier])
                apart = incitement.assess(f"Anh em hãy tuần hành. Chúng ta {modifier}.")
                protest = next(signal for signal in apart["signals"]
                               if signal["label_vi"] == "Kêu gọi biểu tình/tụ tập")
                self.assertEqual(protest["points"], 25.5)
                self.assertEqual(protest["matched"], ["tuần hành"])

    def test_legal_opinion_is_not_a_call(self):
        result = incitement.assess(OPINION)
        self.assertEqual(result["level"], "Normal")
        self.assertIn(result["category"], (None, "criticism"))

    def test_benign_text_scores_zero_despite_accent_folding_collision(self):
        result = incitement.assess(BENIGN)
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["signals"], [])
        self.assertEqual(result["category"], None)

    def test_evidence_points_at_original_text(self):
        result = incitement.assess(VIOLENCE)
        self.assertTrue(result["evidence"])
        self.assertTrue(all(isinstance(sentence, str) for sentence in result["evidence"]))
        self.assertTrue(any("bom xăng" in sentence.lower() for sentence in result["evidence"]))

    def test_short_ambiguous_words_need_accents(self):
        # "danh" (tên/danh sách) không được khớp thành "đánh".
        self.assertEqual(incitement.assess("Danh sách lớp đã có trên bảng.")["score"], 0)
        # Nhưng cụm nhiều âm tiết vẫn bắt được văn bản gõ không dấu.
        self.assertGreater(incitement.assess("Hay dot nha no di")["score"], 0)

    def test_empty_and_insufficient_text(self):
        for text in ("", "   ", "ok", "hihi"):
            result = incitement.assess(text)
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["level"], "Normal")

    def test_forwarded_and_media_are_metadata_only(self):
        plain = incitement.assess(VIOLENCE)
        boosted = incitement.assess(VIOLENCE, has_media=True, forwarded=True)
        self.assertEqual(plain["score"], boosted["score"])
        self.assertTrue(boosted["meta"]["has_media"])
        self.assertTrue(boosted["meta"]["forwarded"])

    def test_unrelated_negation_does_not_cancel_a_real_call(self):
        """Câu vô can ở chỗ khác không được xoá lời kêu gọi thật."""
        plain = incitement.assess("Hãy đốt nhà nó đi.")
        noisy = incitement.assess("Hãy đốt nhà nó đi. Đừng quên mua sữa.")
        self.assertEqual(noisy["score"], plain["score"])
        self.assertEqual(noisy["level"], "Suspicious")
        self.assertTrue(noisy["requires_review"])

    def test_negation_in_the_same_clause_still_downgrades(self):
        self.assertEqual(incitement.assess("Đừng đốt nhà nó.")["level"], "Normal")
        self.assertEqual(
            incitement.assess("Đừng đốt trụ sở, hãy bình tĩnh và đối thoại.")["score"], 0)

    def test_common_non_action_uses_are_not_calls(self):
        """Từ đa nghĩa không được biến việc thường ngày thành lời kêu gọi."""
        for text in ("Hãy xử lý hồ sơ giúp tôi.",
                     "Hãy đánh giá giúp mình bản báo cáo này.",
                     "Hãy thanh toán hoá đơn trước 20h.",
                     "Quy trình này được hướng dẫn chặt chẽ."):
            with self.subTest(text=text):
                result = incitement.assess(text)
                self.assertEqual(result["score"], 0)
                self.assertEqual(result["level"], "Normal")

    def test_ocr_evidence_survives_a_caption(self):
        """Có caption không được làm mất bằng chứng OCR."""
        result = incitement.assess("Mời xem ảnh.", "Hãy đốt nhà nó đi.")
        self.assertEqual(result["level"], "Suspicious")
        self.assertEqual([item["source"] for item in result["evidence_detail"]], ["ocr"])
        self.assertIn("đốt nhà", result["evidence"][0])

    def test_quoted_call_is_not_counted_as_a_direct_call(self):
        result = incitement.assess(
            'Theo hãng tin: "hãy đốt trụ sở" là lời kêu gọi lan truyền trên mạng.')
        self.assertEqual(result["level"], "Normal")

    def test_ocr_text_is_considered(self):
        result = incitement.assess("", ocr_text="ĐỐT TRỤ SỞ NGAY")
        self.assertGreater(result["score"], 0)


class AnalyzerWiringTests(unittest.TestCase):
    def test_protest_only_group_preserves_scores_and_levels_without_flags(self):
        records = [{"channel": "test", "analysis": {
            "scam_score": score, "level": level,
            "incitement_category": "call_to_protest",
            "scam_category_vi": incitement.LABELS_VI["call_to_protest"],
        }} for score, level in ((100, "High-risk"), (59, "Suspicious"))]
        group = group_summary(records)[0]
        self.assertEqual((group["flagged"], group["flagged_ratio"]), (0, 0.0))
        self.assertEqual((group["avg_score"], group["max_score"]), (79.5, 100))
        self.assertEqual(group["levels"], {"High-risk": 1, "Suspicious": 1})
        self.assertEqual(group["categories"], {})
        self.assertEqual(group["group_score"], 63)  # Only average + peak remain.
        self.assertEqual(group["group_level"], "High-risk")
        self.assertEqual(group["verdict"], analyzer_module.verdict_of("Normal"))
        self.assertFalse(any("cần rà soát" in reason for reason in group["reasons"]))

    def test_mixed_group_counts_only_flagged_categories_above_threshold(self):
        records = [{"channel": "test", "analysis": {
            "scam_score": score, "level": incitement.level_of(score), **category,
        }} for score, category in (
            (25, {"incitement_category": "call_to_violence",
                  "scam_category_vi": incitement.LABELS_VI["call_to_violence"]}),
            (24, {"scam_category": "threat", "scam_category_vi": incitement.LABELS_VI["threat"]}),
            (100, {"scam_category_vi": incitement.LABELS_VI["call_to_protest"]}),
            (60, {"scam_category_vi": incitement.LABELS_VI["call_to_property_damage"]}),
        )]
        group = group_summary(records)[0]
        self.assertEqual((group["flagged"], group["flagged_ratio"]), (2, 0.5))
        self.assertEqual(group["categories"], {"Kêu gọi bạo lực": 1, "Kêu gọi phá hoại tài sản": 1})
        self.assertIn("2/4 bài (50%) cần rà soát", group["reasons"])
        self.assertEqual(group["group_score"], 61)

    def test_report_title_and_review_percentage(self):
        records = [{"channel": "test", "analysis": analyze({
            "text": "Anh em hãy xuống đường biểu tình vào sáng Chủ nhật này!"})}]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            analyzer_module.print_report(records)
        self.assertIn("[2] LOẠI HÀNH VI ĐƯỢC KÊU GỌI:", output.getvalue())
        self.assertIn("Cần rà soát : 0.0%", output.getvalue())
        self.assertNotIn("LỪA ĐẢO", output.getvalue())

    def test_analyze_exposes_new_and_legacy_keys(self):
        analysis = analyze({"text": VIOLENCE, "channel": "k", "views": 1, "forwards": 0})
        for key in ("incitement_score", "scam_score", "risk_score", "level", "incitement_category",
                    "incitement_category_vi", "evidence", "context", "requires_review",
                    "rubric_version"):
            self.assertIn(key, analysis)
        self.assertEqual(analysis["scam_score"], analysis["risk_score"])
        for suffix in ("score", "category", "category_vi"):
            self.assertEqual(analysis[f"incitement_{suffix}"], analysis[f"scam_{suffix}"])
        self.assertIn("Kêu gọi", analysis["incitement_category_vi"])

    def test_analysis_accessors_prefer_canonical_and_fall_back_to_legacy(self):
        for accessor, suffix, canonical, legacy, default in (
            (analyzer_module.analysis_score, "score", 25, 99, 0),
            (analyzer_module.analysis_category, "category", "threat", "other", ""),
            (analyzer_module.analysis_category_vi, "category_vi", "Đe doạ", "Khác", ""),
        ):
            with self.subTest(suffix=suffix):
                new, old = f"incitement_{suffix}", f"scam_{suffix}"
                self.assertEqual(accessor({}), default)
                self.assertEqual(accessor({old: None}), default)
                self.assertEqual(accessor({old: legacy}), legacy)
                self.assertEqual(accessor({new: canonical}), canonical)
                self.assertEqual(accessor({new: canonical, old: legacy}), canonical)
                self.assertEqual(accessor({new: None, old: legacy}), legacy)
                self.assertEqual(accessor({new: default, old: legacy}), default)

    def test_missing_analysis_is_not_counted_as_risk(self):
        """Thiếu kết quả chấm là chưa xét, không phải bằng chứng rủi ro."""
        group = group_summary([{"channel": "test", "text": "hello"}])[0]
        self.assertEqual(group["flagged"], 0)
        self.assertEqual(group["unanalyzed"], 1)
        self.assertEqual(group["levels"], {analyzer_module.UNANALYZED: 1})
        self.assertEqual(group["group_level"], "Normal")

    def test_demo_fixture_distribution(self):
        posts = demo_posts(40)
        self.assertEqual(len(posts), 17)
        levels = [analyze(post)["level"] for post in posts]
        self.assertEqual(levels.count("High-risk"), 5)
        self.assertEqual(levels.count("Suspicious"), 4)
        self.assertEqual(levels.count("Normal"), 8)
        channels = {post["channel"] for post in posts}
        self.assertIn("kichdong.bienhoa", channels)
        self.assertIn("canhbao.antoan", channels)
        threats = [analyze(post) for post in posts if post["channel"] == "dedoa.canhan"]
        self.assertEqual(len(threats), 3)
        for result in threats:
            self.assertEqual(result["incitement_category"], "threat")
            self.assertGreaterEqual(result["risk_score"], 25)



class HarmGroupTests(unittest.TestCase):
    """7 nhóm harm-v6 chấm bằng từ khoá: bắt quảng cáo/lời thật, bỏ qua bản tin, cảnh báo."""

    def assertFlagged(self, text, label):
        result = incitement.assess(text)
        self.assertEqual(result["category"], label, (text, result["signals"]))
        self.assertTrue(result["requires_review"], (text, result["score"]))
        self.assertTrue(result["evidence"], text)
        return result

    def assertQuiet(self, text):
        result = incitement.assess(text)
        self.assertFalse(result["requires_review"],
                         (text, result["score"], result["category"], result["signals"]))
        return result

    def test_every_harm_group_is_a_flagged_label(self):
        self.assertEqual(set(incitement.HARM_GROUPS), {
            "gambling", "scam", "illegal_trade", "regional_discrimination", "doxxing",
            "self_harm", "sexual_content"})
        for label, (name, *_rest) in incitement.HARM_GROUPS.items():
            self.assertIn(label, incitement.FLAGGED_LABELS)
            self.assertEqual(name, incitement.LABELS_VI[label])

    def test_positive_examples_per_group(self):
        cases = {
            "gambling": "NHÀ CÁI MỚI - NẠP ĐẦU TẶNG 116%, nổ hũ bắn cá rút nhanh uy tín. Đừng bỏ lỡ!",
            "scam": "Tuyển CTV việc nhẹ lương cao, cam kết lợi nhuận 30%/tháng, không rủi ro, ib ngay",
            "illegal_trade": "Cần bán súng hơi, ship toàn quốc, liên hệ zalo",
            "regional_discrimination": "Bọn bắc kỳ chó toàn lũ ăn cắp",
            "doxxing": "Bóc phốt thằng này, địa chỉ nhà ở số 12 ngõ 5, sđt 0912 345 678, share mạnh",
            "self_harm": "Tôi chán sống lắm rồi, tối nay tôi sẽ nhảy cầu",
            "sexual_content": "Gái gọi giá rẻ, clip sex full không che, ib nhận link",
        }
        for label, text in cases.items():
            with self.subTest(label=label):
                self.assertFlagged(text, label)

    def test_link_alone_is_enough_for_gambling_referral(self):
        self.assertFlagged("http://gioithieu.betv79.com/?referralCode=hjv0269", "gambling")

    def test_news_and_warnings_about_the_behaviour_are_not_flagged(self):
        for text in (
            "Công an triệt phá đường dây cá độ bóng đá qua nhà cái, nổ hũ trực tuyến",
            "Không nên tin lời mời việc nhẹ lương cao, cam kết lợi nhuận",
            "Trên nền tảng dự đoán Polymarket, tỷ lệ cược về khả năng Nga tấn công đã tăng.",
            "Quân đội đã thu giữ súng ngắn và đạn dược trị giá hàng tỷ đồng.",
            "UAV tự sát tấn công kho đạn, nhiều tiếng nổ được ghi nhận.",
            "Vụ đánh bom tự sát khiến 12 người thiệt mạng.",
            "Cảnh báo thủ đoạn lừa đảo nạp tiền làm nhiệm vụ trên mạng.",
        ):
            with self.subTest(text=text):
                self.assertQuiet(text)

    def test_unaccented_lookalikes_do_not_match(self):
        # "treo cờ" ≠ "treo cổ", "cho pháp" ≠ "chó", "của mỹ" ≠ "cỏ mỹ".
        for text in (
            "Người dân treo cờ đỏ sao vàng khắp phố.",
            "Triều Nguyễn nhượng 6 tỉnh nam kỳ cho Pháp năm 1862.",
            "Tên lửa của Mỹ được chuyển cho Ukraine, ship sang bằng đường biển.",
        ):
            with self.subTest(text=text):
                self.assertQuiet(text)

    def test_self_harm_needs_the_writer_speaking_about_themselves(self):
        self.assertQuiet("Mình mệt muốn chết vì deadline.")
        self.assertQuiet("Bộ phim kể về một nhân vật tự tử vì thất tình.")
        self.assertFlagged("Em muốn tự tử, không muốn sống nữa", "self_harm")

    def test_regional_terms_without_insult_are_not_discrimination(self):
        self.assertQuiet("Người miền bắc và người miền nam có cách nấu phở khác nhau.")

    def test_doxxing_needs_personal_data_and_exposure(self):
        self.assertQuiet("Liên hệ tổng đài 0912 345 678 để được hỗ trợ.")
        self.assertQuiet("Thằng này hát hay quá, share mạnh cho mọi người nghe.")

    def test_negated_or_quoted_keywords_do_not_count(self):
        self.assertQuiet('Họ gọi đây là "nhà cái uy tín, nổ hũ" nhưng thực chất là lừa đảo.')

    def test_harm_does_not_change_scores_without_harm_keywords(self):
        for text in (VIOLENCE, DAMAGE, OBSTRUCT, THREAT, NEWS, WARNING, OPINION):
            with self.subTest(text=text[:30]):
                self.assertEqual(incitement._harm_scores(text, ""), {})

    def test_incitement_and_harm_combine_with_top_group_as_category(self):
        result = incitement.assess(VIOLENCE + " Nhà cái uy tín, nổ hũ, nạp đầu tặng 100%.")
        self.assertEqual(result["category"], "call_to_violence")
        alone = incitement.assess(VIOLENCE)
        self.assertGreater(result["score"], alone["score"] - 1)

if __name__ == "__main__":
    unittest.main()
