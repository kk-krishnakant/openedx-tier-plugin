"""Compare a learner with the qualified reference group and pick premium content to suggest.

The idea, in four steps:
  1. A learner's CPF (readiness score) has to reach TIER_MATCH_MIN_CPF before any comparison is made.
  2. Then the learner's study pattern is compared with every profile in the qualified group
     (QualifiedProfile rows of the same exam). The pattern is 12 numbers: quiz level, balance, syllabus
     coverage, weekly routine, days studied, trend, breaks, quizzes done, retrying mistakes, videos and
     reading done, videos done, recency. Age, education and other background are never used.
  3. similarity = 1 - (weighted average absolute difference) / MAX_DIFF, never below 0. 100% means identical
     numbers; an average difference of MAX_DIFF (40 points on the 0-100 scale) or more means 0%.
     The learner's match is the average of the K most similar profiles.
  4. At TIER_MATCH_THRESHOLD or above the learner "matches" and PremiumContent items are suggested.

Everything here is plain Python except load_cohort(), premium_for() and recompute_all(), so the maths is
easy to test by hand. The result is stored on StudentTier.match and shown in the learner's panel.
"""
import logging

from django.conf import settings

log = logging.getLogger(__name__)


def _clip(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


# name: (weight, scale to 0-1 where higher is always better)
MATCH_FEATURES = {
    "S_weighted": (2.0, lambda v: _clip(v / 100.0)),
    "balance_index": (1.0, _clip),
    "subjects_covered_frac": (1.0, _clip),
    "regularity_index": (1.5, _clip),
    "active_day_ratio": (1.0, _clip),
    "activity_trend_slope": (0.5, lambda v: _clip(0.5 + v / 2.0)),
    "longest_gap_days": (1.0, lambda v: 1.0 - min(max(v, 0.0) / 14.0, 1.0)),
    "completion_rate": (1.0, _clip),
    "error_retry_ratio": (0.5, _clip),
    "content_completion": (1.5, _clip),
    "video_completion": (1.0, _clip),
    "recency_score": (1.0, _clip),
}
# Shown to the learner as "you vs the group". value shown = raw value * factor, in unit.
DISPLAY = {
    "S_weighted": (1.0, "%"),
    "balance_index": (100.0, "%"),
    "subjects_covered_frac": (100.0, "%"),
    "regularity_index": (100.0, "%"),
    "active_day_ratio": (100.0, "%"),
    "longest_gap_days": (1.0, " days"),
    "completion_rate": (100.0, "%"),
    "error_retry_ratio": (100.0, "%"),
    "content_completion": (100.0, "%"),
    "video_completion": (100.0, "%"),
}
MAX_DIFF = 0.40         # average difference at which two profiles count as completely different
MIN_GAP = 0.08          # a factor is listed only when the group is this far ahead (on the 0-1 scale)
SUBJECT_GAP_POINTS = 10  # subject lists only show subjects where the group scores this much higher


def vector(features):
    """The learner's features scaled to 0-1 (higher is better). Missing numbers count as 0."""
    f = features or {}
    return {name: scale(float(f.get(name, 0.0) or 0.0)) for name, (_, scale) in MATCH_FEATURES.items()}


def similarity(a, b):
    """1 - (weighted mean absolute difference of two scaled vectors) / MAX_DIFF, between 0 and 1."""
    total = sum(w for w, _ in MATCH_FEATURES.values())
    diff = sum(w * abs(a[n] - b[n]) for n, (w, _) in MATCH_FEATURES.items())
    return max(0.0, 1.0 - diff / total / MAX_DIFF)


def settings_values():
    return dict(
        min_cpf=getattr(settings, "TIER_MATCH_MIN_CPF", 0.50),
        threshold=getattr(settings, "TIER_MATCH_THRESHOLD", 0.80),
        k=getattr(settings, "TIER_MATCH_K", 5),
        min_cohort=getattr(settings, "TIER_MATCH_MIN_COHORT", 5),
    )


def compare(features, subject_scores, cohort, *, cpf, min_cpf, threshold, k, min_cohort):
    """cohort: list of {"features": {...}, "subject_scores": {...}, "source": "synthetic"|"verified"}.
    Returns the dict stored in StudentTier.match."""
    base = {"state": "locked", "cpf_now": None if cpf is None else round(100 * cpf, 1),
            "cpf_needed": round(100 * min_cpf, 1), "threshold": round(100 * threshold), "similarity": None,
            "cohort_size": len(cohort), "cohort_source": None, "gaps": [], "subject_gaps": []}
    if cpf is None or cpf < min_cpf:
        return base
    if len(cohort) < min_cohort:
        base["state"] = "no_cohort"
        return base

    me = vector(features)
    ranked = sorted(((similarity(me, vector(c["features"])), c) for c in cohort), key=lambda t: -t[0])
    near = ranked[: max(1, min(k, len(ranked)))]
    sim = sum(s for s, _ in near) / len(near)

    gaps = []
    for name, (weight, _) in MATCH_FEATURES.items():
        if name not in DISPLAY:
            continue
        group_scaled = sum(vector(c["features"])[name] for _, c in near) / len(near)
        gap = group_scaled - me[name]
        if gap >= MIN_GAP:
            factor, unit = DISPLAY[name]
            group_raw = sum(float(c["features"].get(name, 0.0) or 0.0) for _, c in near) / len(near)
            gaps.append({"feature": name, "you": round(float((features or {}).get(name, 0.0) or 0.0) * factor, 1),
                         "group": round(group_raw * factor, 1), "unit": unit, "_rank": weight * gap})
    gaps.sort(key=lambda g: -g["_rank"])
    for g in gaps:
        del g["_rank"]

    subject_gaps = []
    mine = subject_scores or {}
    for subject in sorted({s for _, c in near for s in c["subject_scores"]}):
        vals = [c["subject_scores"][subject] for _, c in near if subject in c["subject_scores"]]
        group = sum(vals) / len(vals)
        you = mine.get(subject)
        if you is None or group - you >= SUBJECT_GAP_POINTS:
            subject_gaps.append({"subject": subject, "you": None if you is None else round(you, 1), "group": round(group, 1)})
    subject_gaps.sort(key=lambda g: -(g["group"] - (g["you"] or 0.0)))

    sources = {c["source"] for _, c in near}
    base.update(
        state="matched" if sim >= threshold else "not_matched",
        similarity=round(100 * sim, 1),
        cohort_source=sources.pop() if len(sources) == 1 else "mixed",
        gaps=gaps[:3], subject_gaps=subject_gaps[:3],
    )
    return base


def load_cohort(exam, exclude_user_id=None):
    from .models import QualifiedProfile

    rows = QualifiedProfile.objects.filter(exam=exam, active=True)
    if exclude_user_id is not None:
        rows = rows.exclude(user_id=exclude_user_id)  # a learner is never compared with themselves
    return [{"features": r.features, "subject_scores": r.subject_scores, "source": r.source} for r in rows]


def compute_match(exam, user_id, features, subject_scores, score):
    """Match for one learner using the stored qualified group. Never raises."""
    try:
        return compare(features, subject_scores, load_cohort(exam, user_id), cpf=score, **settings_values())
    except Exception:  # a problem here must never stop the tier from being saved
        log.exception("tier_plugin: could not compute the qualified-group match")
        return {}


def premium_for(course_id, subject_scores, subjects, limit=4):
    """PremiumContent for a course, most useful first: items for the learner's weakest or untouched subjects,
    then items for everyone. Items for subjects the learner is already strong in are left out."""
    from .models import PremiumContent

    mine = subject_scores or {}
    picked = []
    for item in PremiumContent.objects.filter(course_id=course_id, active=True):
        if not item.subject:
            rank = (1, 0.0)
        elif item.subject not in subjects:
            continue
        elif item.subject not in mine:
            rank = (0, -1.0)
        elif mine[item.subject] < 75.0:
            rank = (0, mine[item.subject])
        else:
            continue
        picked.append((rank, item.order, item.id, item))
    picked.sort(key=lambda t: t[:3])
    return [{"title": i.title, "description": i.description, "subject": i.subject, "url": i.url}
            for _, _, _, i in picked[:limit]]


def recompute_all(exam=None, course_id=None):
    """Re-run the comparison for stored learners (after the qualified group or the settings changed).
    Uses the stored numbers only, so it needs no Open edX data. Returns the number of rows updated."""
    from .models import StudentTier

    rows = StudentTier.objects.all()
    if exam:
        rows = rows.filter(exam=exam)
    if course_id:
        rows = rows.filter(course_id=course_id)
    n = 0
    for row in rows:
        row.match = compute_match(row.exam, row.user_id, row.features, row.subject_scores, row.score)
        row.save(update_fields=["match"])
        n += 1
    return n
