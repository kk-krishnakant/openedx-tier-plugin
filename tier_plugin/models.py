from django.conf import settings
from django.db import models


class StudentTier(models.Model):
    """The latest tier given to one learner in one course."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    course_id = models.CharField(max_length=255, db_index=True)
    exam = models.CharField(max_length=32, blank=True, default="")
    tier = models.CharField(max_length=32)
    score = models.FloatField(null=True, blank=True)
    # The exact inputs the model saw, so every tier can be explained later.
    features = models.JSONField(default=dict)
    subject_scores = models.JSONField(default=dict)
    # Per-feature impact on the score (SHAP values from your model, or the composite breakdown).
    explanation = models.JSONField(default=list, blank=True)
    # Comparison with the qualified reference group (see match.py). Empty until the learner's CPF is high enough.
    match = models.JSONField(default=dict, blank=True)
    model_version = models.CharField(max_length=64, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = (("user", "course_id"),)

    def __str__(self):
        return "%s | %s | %s" % (self.user_id, self.course_id, self.tier)


class QualifiedProfile(models.Model):
    """One member of the qualified reference group: the study pattern of someone who reached the
    CPF bar (synthetic) or who really cleared the exam (verified).

    New learners are compared with these rows. Only the numbers are used, never names or background."""

    SYNTHETIC, VERIFIED = "synthetic", "verified"
    SOURCES = ((SYNTHETIC, "Synthetic (made up for testing)"), (VERIFIED, "Verified (learner really cleared the exam)"))

    exam = models.CharField(max_length=32, db_index=True)
    source = models.CharField(max_length=16, choices=SOURCES, default=SYNTHETIC)
    label = models.CharField(max_length=120, blank=True, help_text="e.g. persona name or exam year")
    cpf = models.FloatField(help_text="Readiness score (0-1) when this profile was added")
    features = models.JSONField(default=dict)
    subject_scores = models.JSONField(default=dict)
    # Optional link for verified rows only. Needs the learner's consent before you use real data.
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return "%s | %s | cpf %.2f" % (self.exam, self.source, self.cpf)


class PremiumContent(models.Model):
    """Content you want to recommend to learners who match the qualified group. Tagging it here does not
    lock it: access control (paid track, cohort) is still done in Open edX. This only decides what is suggested."""

    course_id = models.CharField(max_length=255, db_index=True)
    title = models.CharField(max_length=200)
    description = models.CharField(max_length=400, blank=True)
    subject = models.CharField(max_length=120, blank=True, help_text="Leave empty for content useful to everyone")
    url = models.CharField(max_length=500, blank=True, help_text="Where the learner goes (a course page or a sales page)")
    order = models.PositiveIntegerField(default=100)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ("order", "id")

    def __str__(self):
        return "%s | %s" % (self.course_id, self.title)
