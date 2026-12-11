from django.contrib import admin, messages

from . import match
from .models import PremiumContent, QualifiedProfile, StudentTier


@admin.register(StudentTier)
class StudentTierAdmin(admin.ModelAdmin):
    list_display = ("user", "course_id", "exam", "tier", "score", "match_state", "match_similarity", "model_version", "updated_at")
    list_filter = ("exam", "tier", "course_id")
    search_fields = ("user__username", "user__email")
    readonly_fields = ("features", "subject_scores", "explanation", "match", "updated_at")
    actions = ["mark_cleared_exam"]

    @admin.display(description="Match")
    def match_state(self, obj):
        return (obj.match or {}).get("state", "")

    @admin.display(description="Similarity %")
    def match_similarity(self, obj):
        return (obj.match or {}).get("similarity")

    @admin.action(description="Mark as cleared the exam (adds a verified qualified profile)")
    def mark_cleared_exam(self, request, queryset):
        """Use only for learners who really cleared the exam and agreed to their study pattern being used.
        Only numbers are copied (no name or email); the row keeps a link so it can be removed on request."""
        added = 0
        for row in queryset.exclude(score__isnull=True):
            _, created = QualifiedProfile.objects.get_or_create(
                exam=row.exam, source=QualifiedProfile.VERIFIED, user=row.user,
                defaults=dict(label="cleared", cpf=row.score, features=row.features, subject_scores=row.subject_scores))
            added += created
        n = match.recompute_all()
        self.message_user(request, "Added %d verified profiles. Re-ran the comparison for %d learners." % (added, n), messages.SUCCESS)


@admin.register(QualifiedProfile)
class QualifiedProfileAdmin(admin.ModelAdmin):
    list_display = ("exam", "source", "label", "cpf", "active", "created_at")
    list_filter = ("exam", "source", "active")
    readonly_fields = ("features", "subject_scores", "created_at")
    actions = ["deactivate", "activate"]

    @admin.action(description="Set inactive (left out of comparisons)")
    def deactivate(self, request, queryset):
        queryset.update(active=False)
        match.recompute_all()

    @admin.action(description="Set active")
    def activate(self, request, queryset):
        queryset.update(active=True)
        match.recompute_all()


@admin.register(PremiumContent)
class PremiumContentAdmin(admin.ModelAdmin):
    list_display = ("title", "course_id", "subject", "order", "active")
    list_filter = ("course_id", "active")
    search_fields = ("title", "subject")
