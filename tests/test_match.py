import os
import tempfile
from datetime import datetime, timezone
from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings

from tier_plugin import cohort, dummy, features, match, progress
from tier_plugin.admin import StudentTierAdmin
from tier_plugin.models import PremiumContent, QualifiedProfile, StudentTier
from tier_plugin.service import compute_and_save

NOW = datetime(2026, 10, 24, 12, 0, tzinfo=timezone.utc)
COURSE = "course-v1:T+G+1"


def feats(**kw):
    f = {k: 0.0 for k in features.FEATURE_ORDER}
    f.update(S_weighted=80.0, balance_index=0.8, subjects_covered_frac=0.8, regularity_index=0.8,
             active_day_ratio=0.5, longest_gap_days=3.0, completion_rate=0.8, error_retry_ratio=0.4,
             content_completion=0.8, video_completion=0.8, recency_score=0.9)
    f.update(kw)
    return f


def member(source="synthetic", subject_scores=None, **kw):
    return {"features": feats(**kw), "subject_scores": subject_scores or {}, "source": source}


PARAMS = dict(min_cpf=0.5, threshold=0.8, k=5, min_cohort=5)


class SimilarityMathTest(TestCase):
    """Numbers worked out by hand. The 12 weights add up to 13.0 (2+1+1+1.5+1+.5+1+1+.5+1.5+1+1)."""

    def test_weights_total(self):
        self.assertAlmostEqual(sum(w for w, _ in match.MATCH_FEATURES.values()), 13.0)

    def test_identical_is_one(self):
        v = match.vector(feats())
        self.assertAlmostEqual(match.similarity(v, v), 1.0)

    def test_one_feature_20_points_apart(self):
        # S_weighted 80 vs 60: scaled gap 0.2, weight 2 -> 0.4 / 13 = 0.030769; / MAX_DIFF 0.4 -> 0.076923
        a, b = match.vector(feats()), match.vector(feats(S_weighted=60.0))
        self.assertAlmostEqual(match.similarity(a, b), 1 - 0.4 / 13 / 0.4, places=6)  # 0.923077

    def test_far_apart_is_zero_not_negative(self):
        zero = {k: 0.0 for k in features.FEATURE_ORDER}
        self.assertEqual(match.similarity(match.vector(feats(S_weighted=100.0, content_completion=1.0, regularity_index=1.0,
                                                             completion_rate=1.0, video_completion=1.0, recency_score=1.0,
                                                             subjects_covered_frac=1.0, balance_index=1.0, active_day_ratio=1.0)),
                                          match.vector(zero)), 0.0)

    def test_longest_gap_scaling(self):
        self.assertAlmostEqual(match.vector(feats(longest_gap_days=7.0))["longest_gap_days"], 0.5)
        self.assertEqual(match.vector(feats(longest_gap_days=40.0))["longest_gap_days"], 0.0)


class CompareTest(TestCase):
    def test_locked_below_min_cpf(self):
        m = match.compare(feats(), {}, [member()] * 6, cpf=0.45, **PARAMS)
        self.assertEqual((m["state"], m["cpf_now"], m["cpf_needed"], m["similarity"]), ("locked", 45.0, 50.0, None))

    def test_locked_when_no_cpf(self):
        self.assertEqual(match.compare(feats(), {}, [member()] * 6, cpf=None, **PARAMS)["state"], "locked")

    def test_no_cohort_when_group_too_small(self):
        self.assertEqual(match.compare(feats(), {}, [member()] * 4, cpf=0.7, **PARAMS)["state"], "no_cohort")

    def test_average_of_k_nearest(self):
        # members at S_weighted 80 (sim 1), 60 (sim 0.923077), 0 (sim 0.692308); k=2 -> (1 + 0.923077)/2 = 0.961538
        group = [member(S_weighted=80.0), member(S_weighted=60.0), member(S_weighted=0.0)]
        m = match.compare(feats(), {}, group, cpf=0.7, min_cpf=0.5, threshold=0.8, k=2, min_cohort=2)
        self.assertEqual((m["state"], m["similarity"]), ("matched", 96.2))
        m = match.compare(feats(), {}, group, cpf=0.7, min_cpf=0.5, threshold=0.8, k=3, min_cohort=2)
        self.assertAlmostEqual(m["similarity"], 100 * (1 + 0.923077 + 0.692308) / 3, places=1)  # 87.2

    def test_threshold_decides_matched(self):
        group = [member(S_weighted=60.0)] * 5      # similarity 0.923077
        self.assertEqual(match.compare(feats(), {}, group, cpf=0.7, **PARAMS)["state"], "matched")
        self.assertEqual(match.compare(feats(), {}, group, cpf=0.7, **dict(PARAMS, threshold=0.95))["state"], "not_matched")

    def test_gaps_name_what_the_group_does_better(self):
        group = [member(content_completion=0.9, longest_gap_days=2.0)] * 5
        me = feats(content_completion=0.2, longest_gap_days=10.0)
        m = match.compare(me, {}, group, cpf=0.7, **PARAMS)
        by = {g["feature"]: g for g in m["gaps"]}
        self.assertEqual((by["content_completion"]["you"], by["content_completion"]["group"], by["content_completion"]["unit"]), (20.0, 90.0, "%"))
        self.assertEqual((by["longest_gap_days"]["you"], by["longest_gap_days"]["group"], by["longest_gap_days"]["unit"]), (10.0, 2.0, " days"))
        # content gap 0.7 x weight 1.5 = 1.05 beats breaks gap (0.8571-0.2857 = 0.5714 x 1) = 0.571
        self.assertEqual(m["gaps"][0]["feature"], "content_completion")

    def test_no_gap_when_learner_is_ahead_or_close(self):
        group = [member(content_completion=0.75)] * 5     # learner 0.8 is ahead; others equal
        self.assertEqual(match.compare(feats(), {}, group, cpf=0.7, **PARAMS)["gaps"], [])

    def test_subject_gaps(self):
        group = [member(subject_scores={"Algorithms": 80.0, "Compiler Design": 75.0, "Digital Logic": 60.0})] * 5
        mine = {"Algorithms": 55.0, "Compiler Design": 70.0}      # 25 behind, 5 behind (not listed), not started
        m = match.compare(feats(), mine, group, cpf=0.7, **PARAMS)
        # biggest gap first; a subject not started counts as a gap of the whole group score (60 > 25)
        self.assertEqual(m["subject_gaps"], [{"subject": "Digital Logic", "you": None, "group": 60.0},
                                             {"subject": "Algorithms", "you": 55.0, "group": 80.0}])

    def test_source_label(self):
        self.assertEqual(match.compare(feats(), {}, [member("synthetic")] * 5, cpf=0.7, **PARAMS)["cohort_source"], "synthetic")
        mixed = [member("synthetic")] * 3 + [member("verified")] * 2
        self.assertEqual(match.compare(feats(), {}, mixed, cpf=0.7, **PARAMS)["cohort_source"], "mixed")

    def test_background_is_not_an_input(self):
        """Age and education are never part of the comparison."""
        self.assertFalse({"age", "level_of_education"} & set(match.MATCH_FEATURES))


@override_settings(TIER_COURSE_EXAMS={COURSE: "gate_cse"})
class CohortTest(TestCase):
    def test_only_tier_1_above_the_bar_is_qualified(self):
        built = cohort.build_synthetic("gate_cse", 0.70, per_persona=6, seed=1, now=NOW)
        personas = {p for p, _, _, _ in built}
        self.assertTrue({"steady_topper", "consistent_average"} <= personas)
        # steady-habit personas that fail a guard rail or the bar are left out
        self.assertFalse({"struggling", "early_dropout", "new_joiner", "narrow_specialist"} & personas)
        self.assertTrue(all(cpf >= 0.70 for _, _, _, cpf in built))

    def test_higher_bar_gives_fewer(self):
        low = len(cohort.build_synthetic("gate_cse", 0.65, per_persona=6, seed=1, now=NOW))
        high = len(cohort.build_synthetic("gate_cse", 0.80, per_persona=6, seed=1, now=NOW))
        self.assertGreater(low, high)
        self.assertGreater(high, 0)

    def test_rebuild_replaces_synthetic_but_keeps_verified(self):
        QualifiedProfile.objects.create(exam="gate_cse", source="verified", cpf=0.9, features=feats(), subject_scores={})
        cohort.save_synthetic("gate_cse", 0.7, per_persona=3, seed=1)
        n = QualifiedProfile.objects.filter(source="synthetic").count()
        cohort.save_synthetic("gate_cse", 0.7, per_persona=3, seed=1)
        self.assertEqual(QualifiedProfile.objects.filter(source="synthetic").count(), n)
        self.assertEqual(QualifiedProfile.objects.filter(source="verified").count(), 1)


@override_settings(TIER_COURSE_EXAMS={COURSE: "gate_cse"}, TIER_SHOW_TO_LEARNERS=True)
class EndToEndTest(TestCase):
    """Seed dummy learners, build the qualified group, and check who gets compared, matched and recommended."""

    def setUp(self):
        out = os.path.join(tempfile.mkdtemp(), "r.csv")
        call_command("seed_dummy_learners", course_id=COURSE, count=8, report=out)
        call_command("seed_qualified_cohort", exam="gate_cse", min_cpf=0.70, per_persona=10, course_id=COURSE)

    def row(self, n):
        return StudentTier.objects.get(user__username="dummy_gate_%02d" % n)

    def test_personas_in_order_are_what_we_think(self):
        # 1 steady_topper, 2 consistent_average, 3 fast_improver, 4 slipping, 5 struggling, 6 crammer, 7 early_dropout, 8 narrow_specialist
        self.assertEqual(dummy.persona_cycle(8)[:8], ["steady_topper", "consistent_average", "fast_improver", "slipping",
                                                      "struggling", "crammer", "early_dropout", "narrow_specialist"])

    def test_strong_learners_match(self):
        for n in (1, 2, 3):
            self.assertEqual(self.row(n).match["state"], "matched", n)
            self.assertGreaterEqual(self.row(n).match["similarity"], 80)

    def test_weak_learners_do_not(self):
        self.assertEqual(self.row(7).match["state"], "locked")             # early dropout: CPF below the bar
        self.assertEqual(self.row(5).match["state"] in ("locked", "not_matched"), True)
        self.assertNotEqual(self.row(8).match["state"], "matched")         # 3 subjects only
        self.assertNotEqual(self.row(6).match["state"], "matched")         # cramming pattern

    def test_premium_only_for_matched_and_not_for_strong_subjects(self):
        user = get_user_model().objects.get(username="dummy_gate_01")
        d = progress.progress_for(user, COURSE)
        p = d["pathway"]
        self.assertEqual(p["state"], "matched")
        self.assertTrue(p["premium"])
        scores = self.row(1).subject_scores
        for item in p["premium"]:
            self.assertTrue(item["subject"] == "" or scores.get(item["subject"], 0) < 75, item)
        weak = get_user_model().objects.get(username="dummy_gate_07")
        w = progress.progress_for(weak, COURSE)["pathway"]
        self.assertEqual(w["state"], "locked")
        self.assertEqual(w["premium"], [])
        self.assertIn("Reach a CPF of 50", w["headline"])

    def test_not_matched_shows_gaps_but_no_premium(self):
        m = {"state": "not_matched", "similarity": 64.2, "threshold": 80, "cpf_now": 61.0, "cpf_needed": 50.0,
             "cohort_source": "synthetic", "cohort_size": 40,
             "gaps": [{"feature": "content_completion", "you": 20.0, "group": 90.0, "unit": "%"}],
             "subject_gaps": [{"subject": "Algorithms", "you": 40.0, "group": 80.0}]}
        p = progress._pathway(m, [{"title": "x", "description": "", "subject": "", "url": ""}])
        self.assertEqual(p["premium"], [])                       # never suggested without a match
        self.assertEqual(p["headline"], "Your study pattern is 64% similar to the qualified group (80% needed to match)")
        self.assertEqual(p["gaps"][0]["label"], "Videos and reading")
        self.assertIn("Watch the remaining videos", p["gaps"][0]["advice"])
        self.assertEqual(p["subject_gaps"], m["subject_gaps"])

    def test_matched_headline_and_premium_passed_through(self):
        m = {"state": "matched", "similarity": 87.5, "threshold": 80, "cpf_now": 80.0, "cpf_needed": 50.0,
             "cohort_source": "verified", "cohort_size": 40, "gaps": [], "subject_gaps": []}
        p = progress._pathway(m, [{"title": "Mock tests", "description": "d", "subject": "", "url": "/x"}])
        self.assertEqual(p["headline"], "Your study pattern is 88% similar to the qualified group")  # 87.5 rounds half to even
        self.assertEqual([i["title"] for i in p["premium"]], ["Mock tests"])
        self.assertEqual(p["source_note"], "Compared with learners who cleared this exam.")

    def test_pathway_hidden_when_tier_hidden(self):
        user = get_user_model().objects.get(username="dummy_gate_01")
        with override_settings(TIER_SHOW_TO_LEARNERS=False):
            self.assertIsNone(progress.progress_for(user, COURSE)["pathway"])

    def test_demo_premium_items_created_once(self):
        n = PremiumContent.objects.filter(course_id=COURSE).count()
        self.assertEqual(n, 2 + 14)  # two for everyone + one per GATE subject
        call_command("seed_qualified_cohort", exam="gate_cse", min_cpf=0.70, per_persona=3, course_id=COURSE)
        self.assertEqual(PremiumContent.objects.filter(course_id=COURSE).count(), n)

    def test_inactive_premium_is_not_suggested(self):
        PremiumContent.objects.filter(course_id=COURSE).update(active=False)
        user = get_user_model().objects.get(username="dummy_gate_01")
        self.assertEqual(progress.progress_for(user, COURSE)["pathway"]["premium"], [])

    def test_source_note_is_honest_about_synthetic_data(self):
        user = get_user_model().objects.get(username="dummy_gate_01")
        note = progress.progress_for(user, COURSE)["pathway"]["source_note"]
        self.assertIn("example data", note)
        self.assertNotIn("cleared", note)

    def test_disclaimer_present(self):
        user = get_user_model().objects.get(username="dummy_gate_01")
        self.assertIn("does not promise", progress.progress_for(user, COURSE)["pathway"]["note"])


@override_settings(TIER_COURSE_EXAMS={COURSE: "gate_cse"})
class FlagAndAdminTest(TestCase):
    def setUp(self):
        out = os.path.join(tempfile.mkdtemp(), "r.csv")
        call_command("seed_dummy_learners", course_id=COURSE, count=8, report=out)
        self.real = get_user_model().objects.create(username="real_learner")
        sim = dummy.simulate("gate_cse", "steady_topper", 99, NOW)
        f, ss = features.compute_features(now=NOW, **sim)
        StudentTier.objects.create(user=self.real, course_id=COURSE, exam="gate_cse", tier="Tier 1", score=0.85,
                                   features=f, subject_scores=ss, model_version="composite-v1")

    def test_flag_command_takes_dummy_users_only(self):
        call_command("flag_qualified", course_id=COURSE, min_cpf=0.70)
        qs = QualifiedProfile.objects.all()
        self.assertTrue(qs.exists())
        self.assertEqual({q.source for q in qs}, {"synthetic"})
        self.assertTrue(all(q.user.username.startswith("dummy_") for q in qs))
        self.assertFalse(qs.filter(user=self.real).exists())

    def test_flag_command_twice_does_not_duplicate(self):
        call_command("flag_qualified", course_id=COURSE, min_cpf=0.70)
        n = QualifiedProfile.objects.count()
        call_command("flag_qualified", course_id=COURSE, min_cpf=0.70)
        self.assertEqual(QualifiedProfile.objects.count(), n)

    def test_admin_action_makes_verified_profile_without_personal_data(self):
        ma = StudentTierAdmin(StudentTier, admin.site)
        with mock.patch.object(ma, "message_user"):
            ma.mark_cleared_exam(RequestFactory().post("/"), StudentTier.objects.filter(user=self.real))
        q = QualifiedProfile.objects.get()
        self.assertEqual((q.source, q.exam, q.user_id), ("verified", "gate_cse", self.real.id))
        self.assertNotIn("real_learner", str(q.features) + q.label)

    def test_removed_learner_keeps_group_row_but_loses_link(self):
        ma = StudentTierAdmin(StudentTier, admin.site)
        with mock.patch.object(ma, "message_user"):
            ma.mark_cleared_exam(RequestFactory().post("/"), StudentTier.objects.filter(user=self.real))
        self.real.delete()
        self.assertIsNone(QualifiedProfile.objects.get().user_id)

    def test_a_learner_is_not_compared_with_their_own_profile(self):
        QualifiedProfile.objects.create(exam="gate_cse", source="verified", user=self.real, cpf=0.9, features=feats(), subject_scores={})
        self.assertEqual(match.load_cohort("gate_cse", exclude_user_id=self.real.id), [])
        self.assertEqual(len(match.load_cohort("gate_cse")), 1)

    def test_inactive_profiles_are_ignored(self):
        QualifiedProfile.objects.create(exam="gate_cse", source="verified", cpf=0.9, features=feats(), subject_scores={}, active=False)
        self.assertEqual(match.load_cohort("gate_cse"), [])


@override_settings(TIER_COURSE_EXAMS={COURSE: "gate_cse"})
class ServiceMatchTest(TestCase):
    @mock.patch("tier_plugin.features.collect_features")
    def test_match_saved_with_the_tier(self, collect):
        for i in range(6):
            QualifiedProfile.objects.create(exam="gate_cse", cpf=0.8, features=feats(), subject_scores={})
        user = get_user_model().objects.create(username="s1")
        collect.return_value = (feats(), {"Algorithms": 80.0})
        compute_and_save(user, COURSE)
        self.assertEqual(StudentTier.objects.get().match["state"], "matched")

    @mock.patch("tier_plugin.features.collect_features")
    def test_a_matching_error_never_blocks_the_tier(self, collect):
        user = get_user_model().objects.create(username="s2")
        collect.return_value = (feats(), {})
        with mock.patch("tier_plugin.match.load_cohort", side_effect=RuntimeError("boom")):
            compute_and_save(user, COURSE)
        row = StudentTier.objects.get()
        self.assertEqual((row.tier, row.match), ("Tier 1", {}))

    def test_pathway_missing_for_old_rows(self):
        self.assertIsNone(progress._pathway({}, []))
        self.assertIsNone(progress._pathway({"state": "no_cohort"}, []))


class WidgetTest(TestCase):
    def test_panel_has_the_section_and_stays_safe(self):
        from tier_plugin import widget
        self.assertIn("Learners like you", widget.PANEL_HTML)
        self.assertIn("Recommended for you", widget.PANEL_HTML)
        self.assertNotIn("innerHTML", widget.PANEL_HTML)   # server text is inserted with textContent only
        self.assertIn("noopener", widget.PANEL_HTML)
        self.assertIn("https?:", widget.PANEL_HTML)        # links must be http(s) or site-relative
