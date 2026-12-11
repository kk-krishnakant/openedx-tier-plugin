"""Flag stored DUMMY learners whose CPF reached a bar as members of the (synthetic) qualified group.

  ./manage.py lms flag_qualified --course-id course-v1:TestOrg+CS101+gate_2026 --min-cpf 0.70

Only users whose username starts with the dummy prefix are used, so real learners are never added here.
A real learner is added only when you know they cleared the exam: use the Django admin action
"Mark as cleared the exam" on their Student tier row (that makes a verified profile).
"""
from django.core.management.base import BaseCommand

from tier_plugin import match
from tier_plugin.models import QualifiedProfile, StudentTier


class Command(BaseCommand):
    help = "Add dummy learners with CPF >= min-cpf to the synthetic qualified group."

    def add_arguments(self, parser):
        parser.add_argument("--course-id", required=True)
        parser.add_argument("--min-cpf", type=float, default=0.70)
        parser.add_argument("--prefix", default="dummy_")

    def handle(self, *args, **o):
        rows = StudentTier.objects.filter(course_id=o["course_id"], score__gte=o["min_cpf"],
                                          user__username__startswith=o["prefix"]).select_related("user")
        added = 0
        for r in rows:
            _, created = QualifiedProfile.objects.get_or_create(
                exam=r.exam, source=QualifiedProfile.SYNTHETIC, user=r.user, defaults=dict(
                    label=r.user.username, cpf=r.score, features=r.features, subject_scores=r.subject_scores))
            added += created
        self.stdout.write("Flagged %d dummy learners (CPF >= %.2f) as qualified (synthetic)." % (added, o["min_cpf"]))
        self.stdout.write("Re-ran the comparison for %d stored learners." % match.recompute_all(course_id=o["course_id"]))
