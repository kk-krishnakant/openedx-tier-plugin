"""Create the synthetic qualified group, demo premium items, and re-run the comparison for stored learners.

  ./manage.py lms seed_qualified_cohort --exam gate_cse --min-cpf 0.70 --course-id course-v1:TestOrg+CS101+gate_2026

Learners are simulated from the personas, their CPF is computed like a real learner's, and those at or above
--min-cpf become the "qualified" reference group (marked synthetic). Run it again to rebuild.
--course-id also adds demo PremiumContent items for that course (skipped if the course already has any).
"""
from django.core.management.base import BaseCommand, CommandError

from tier_plugin import cohort, match
from tier_plugin.exams import DEFAULT_EXAM_PROFILES, exam_for_course
from tier_plugin.models import PremiumContent


class Command(BaseCommand):
    help = "Build the synthetic qualified reference group (and demo premium items) for an exam."

    def add_arguments(self, parser):
        parser.add_argument("--exam", required=True, choices=sorted(DEFAULT_EXAM_PROFILES))
        parser.add_argument("--min-cpf", type=float, default=0.70, help="readiness 0-1 a simulated learner needs to count as qualified")
        parser.add_argument("--per-persona", type=int, default=15)
        parser.add_argument("--seed", type=int, default=7)
        parser.add_argument("--keep-existing", action="store_true", help="do not delete earlier synthetic rows first")
        parser.add_argument("--course-id", default="", help="also add demo premium items for this course")

    def handle(self, *args, **o):
        kept = cohort.save_synthetic(o["exam"], o["min_cpf"], o["per_persona"], o["seed"], replace=not o["keep_existing"])
        total = sum(kept.values())
        self.stdout.write("Qualified synthetic group for %s: %d profiles (CPF >= %.2f)." % (o["exam"], total, o["min_cpf"]))
        for persona, n in sorted(kept.items(), key=lambda t: -t[1]):
            self.stdout.write("  %-20s %d" % (persona, n))
        if o["course_id"]:
            if exam_for_course(o["course_id"]) != o["exam"]:
                raise CommandError("%s is not listed in TIER_COURSE_EXAMS for exam %s." % (o["course_id"], o["exam"]))
            if PremiumContent.objects.filter(course_id=o["course_id"]).exists():
                self.stdout.write("Premium items already exist for this course, left as they are.")
            else:
                for order, (title, desc, subject) in enumerate(cohort.demo_premium_items(o["exam"]), start=1):
                    PremiumContent.objects.create(course_id=o["course_id"], title=title, description=desc, subject=subject, order=order)
                self.stdout.write("Added demo premium items (edit them in the Django admin).")
        n = match.recompute_all(exam=o["exam"])
        self.stdout.write("Re-ran the comparison for %d stored learners." % n)
