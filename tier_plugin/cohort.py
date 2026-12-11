"""Builds the synthetic qualified group: made-up learners whose CPF reached the bar.

This is only a stand-in. The flow is: simulate many learners from the personas in dummy.py, compute their CPF
with the same code real learners go through, and keep the ones at or above min_cpf. When you have real exam
results, mark the learners who really cleared the exam as qualified (Django admin action) and set the
synthetic rows inactive. Matching then works on real patterns without any code change.
"""
from datetime import datetime, timezone

from . import dummy, features
from .model_adapter import get_backend


def build_synthetic(exam, min_cpf, per_persona=15, seed=7, now=None):
    """Returns [(persona, features, subject_scores, cpf)] for simulated learners that are Tier 1 with cpf >= min_cpf."""
    now = now or datetime.now(timezone.utc)
    backend = get_backend()
    out = []
    for persona in dummy.PERSONAS:
        if persona == "new_joiner":
            continue
        for i in range(per_persona):
            sim = dummy.simulate(exam, persona, "cohort-%s-%d" % (seed, i), now=now)
            f, subject_scores = features.compute_features(now=now, **sim)
            pred = backend.predict(f, {"exam": exam, "subject_scores": subject_scores})
            # The bar is the CPF AND the tier's own guard rails (a learner who tried only a few subjects or
            # scores low is not "qualified" however steady the habits are), so Tier 1 is required too.
            if pred.tier == "Tier 1" and pred.score is not None and pred.score >= min_cpf:
                out.append((persona, f, subject_scores, pred.score))
    return out


def save_synthetic(exam, min_cpf, per_persona=15, seed=7, replace=True, now=None):
    """Stores the synthetic qualified group. Returns {persona: count kept}."""
    from .models import QualifiedProfile

    if replace:
        QualifiedProfile.objects.filter(exam=exam, source=QualifiedProfile.SYNTHETIC).delete()
    kept = {}
    for persona, f, subject_scores, cpf in build_synthetic(exam, min_cpf, per_persona, seed, now):
        QualifiedProfile.objects.create(exam=exam, source=QualifiedProfile.SYNTHETIC, label=persona, cpf=cpf,
                                        features=f, subject_scores=subject_scores)
        kept[persona] = kept.get(persona, 0) + 1
    return kept


def demo_premium_items(exam):
    """Placeholder premium items (edit or delete them in the admin). One per subject plus two for everyone."""
    from .exams import get_profile

    items = [("Full-length mock test series", "Timed mock tests that follow the real exam pattern.", "")]
    items.append(("Live doubt-clearing sessions", "Weekly sessions to clear your weakest topics.", ""))
    for subject in get_profile(exam)["subjects"]:
        items.append(("Advanced practice: %s" % subject, "Harder problems and previous-year style questions.", subject))
    return items
