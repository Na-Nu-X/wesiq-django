import secrets

import app.models
import django.db.models.deletion
from django.db import migrations, models


def fillPublicIds(apps, schema_editor):
    RecordedActivity = apps.get_model("app", "RecordedActivity")

    for one_activity in RecordedActivity.objects.filter(public_id__isnull = True):
        one_activity.public_id = secrets.token_urlsafe(7) # Generates Random Characters For Public ID
        one_activity.save(update_fields = ["public_id"])


class Migration(migrations.Migration):

    dependencies = [
        ("app", "0090_recordedactivity_recordedactivityforum"),
    ]

    operations = [
        # Public ID (Nullable First, So Existing Rows Get A Unique Value Before The Constraint)
        migrations.AddField(
            model_name = "recordedactivity",
            name = "public_id",
            field = models.CharField(editable = False, help_text = "Public ID of the activity.", max_length = 15, null = True, verbose_name = "Public ID"),
        ),
        migrations.RunPython(fillPublicIds, migrations.RunPython.noop),
        migrations.AlterField(
            model_name = "recordedactivity",
            name = "public_id",
            field = models.CharField(db_index = True, editable = False, help_text = "Public ID of the activity.", max_length = 15, unique = True, verbose_name = "Public ID"),
        ),

        # Workout Snapshot
        migrations.AddField(
            model_name = "recordedactivity",
            name = "activity",
            field = models.OneToOneField(blank = True, help_text = "The recorded workout that was shared (Old workouts are deleted, so its data is copied below).", null = True, on_delete = django.db.models.deletion.SET_NULL, related_name = "recorded_activity", to = "app.activity", verbose_name = "Activity"),
        ),
        migrations.AddField(
            model_name = "recordedactivity",
            name = "elapsed_time",
            field = models.PositiveIntegerField(default = 0, help_text = "Duration of the shared workout in seconds.", verbose_name = "Elapsed Time (Seconds)"),
        ),
        migrations.AddField(
            model_name = "recordedactivity",
            name = "gained_xp",
            field = models.PositiveIntegerField(default = 0, help_text = "Amount of XP received for the shared workout.", verbose_name = "Gained XP"),
        ),
        migrations.AddField(
            model_name = "recordedactivity",
            name = "type",
            field = models.CharField(blank = True, help_text = "Training plan title of the shared workout.", max_length = 50, null = True, verbose_name = "Type"),
        ),
        migrations.AddField(
            model_name = "recordedactivity",
            name = "training_plan_summary",
            field = models.JSONField(blank = True, default = list, help_text = "Exercises of the shared workout (Elapsed time and XP per exercise).", null = True, verbose_name = "Training Plan Summary"),
        ),

        # Photos And Videos
        migrations.CreateModel(
            name = "RecordedActivityMedia",
            fields = [
                ("id", models.BigAutoField(auto_created = True, primary_key = True, serialize = False, verbose_name = "ID")),
                ("file", models.FileField(help_text = "Path to the file.", upload_to = app.models.getRecordedActivityUploadPath, verbose_name = "File")),
                ("thumbnail", models.ImageField(blank = True, help_text = "Path to the video thumbnail.", null = True, upload_to = app.models.getRecordedActivityUploadPath, verbose_name = "Thumbnail")),
                ("is_video", models.BooleanField(default = False, help_text = "Stores the information if the uploaded file is a video.", verbose_name = "Is Video")),
                ("is_muted", models.BooleanField(default = False, help_text = "Stores the information if the uploaded video is muted.", verbose_name = "Is Muted Video")),
                ("is_processed", models.BooleanField(default = False, help_text = "Stores the information if the uploaded file is already processed.", verbose_name = "Is Processed")),
                ("celery_task_id", models.CharField(blank = True, help_text = "ID of the compression task (Revoked when the activity is deleted during processing).", max_length = 255, null = True, verbose_name = "Celery Task ID")),
                ("original_filename", models.CharField(blank = True, help_text = "Original filename of the uploaded file.", max_length = 255, null = True, verbose_name = "Original Filename")),
                ("original_size", models.BigIntegerField(blank = True, help_text = "Original size of the uploaded file.", null = True, verbose_name = "Original Size")),
                ("compressed_size", models.BigIntegerField(blank = True, help_text = "Compressed size of the uploaded file.", null = True, verbose_name = "Compressed Size")),
                ("order", models.PositiveIntegerField(default = 0, help_text = "Order of the uploaded file in the activity.", verbose_name = "Order")),
                ("activity", models.ForeignKey(help_text = "The activity to which the given medium belongs.", on_delete = django.db.models.deletion.CASCADE, related_name = "media", to = "app.recordedactivity", verbose_name = "Activity")),
            ],
            options = {
                "verbose_name": "Médium aktivity",
                "verbose_name_plural": "Média aktivít",
            },
        ),
    ]
