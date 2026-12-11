from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("tier_plugin", "0003_explanation"),
    ]

    operations = [
        migrations.AddField(
            model_name="studenttier",
            name="match",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.CreateModel(
            name="QualifiedProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("exam", models.CharField(db_index=True, max_length=32)),
                ("source", models.CharField(choices=[("synthetic", "Synthetic (made up for testing)"), ("verified", "Verified (learner really cleared the exam)")], default="synthetic", max_length=16)),
                ("label", models.CharField(blank=True, help_text="e.g. persona name or exam year", max_length=120)),
                ("cpf", models.FloatField(help_text="Readiness score (0-1) when this profile was added")),
                ("features", models.JSONField(default=dict)),
                ("subject_scores", models.JSONField(default=dict)),
                ("active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("user", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name="PremiumContent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("course_id", models.CharField(db_index=True, max_length=255)),
                ("title", models.CharField(max_length=200)),
                ("description", models.CharField(blank=True, max_length=400)),
                ("subject", models.CharField(blank=True, help_text="Leave empty for content useful to everyone", max_length=120)),
                ("url", models.CharField(blank=True, help_text="Where the learner goes (a course page or a sales page)", max_length=500)),
                ("order", models.PositiveIntegerField(default=100)),
                ("active", models.BooleanField(default=True)),
            ],
            options={"ordering": ("order", "id")},
        ),
    ]
