from django.core.management.base import BaseCommand

from tier_plugin import match


class Command(BaseCommand):
    help = "Re-run the qualified-group comparison for stored learners (after changing the group or the settings)."

    def add_arguments(self, parser):
        parser.add_argument("--course-id", default="")
        parser.add_argument("--exam", default="")

    def handle(self, *args, **o):
        n = match.recompute_all(exam=o["exam"] or None, course_id=o["course_id"] or None)
        self.stdout.write("Updated %d learners." % n)
