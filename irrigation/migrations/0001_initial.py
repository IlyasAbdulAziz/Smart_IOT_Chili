# Generated manually to match irrigation/models.py
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="IrrigationLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("start_ms", models.BigIntegerField()),
                ("end_ms", models.BigIntegerField()),
                ("src", models.CharField(default="ml", max_length=20)),
                ("soil0", models.FloatField(default=0.0)),
                ("soil1", models.FloatField(default=0.0)),
                ("note", models.CharField(blank=True, max_length=255)),
                ("skipped", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ["-start_ms"]},
        ),
        migrations.CreateModel(
            name="ScheduleRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("run_key", models.CharField(max_length=80, unique=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.CreateModel(
            name="SensorReading",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("timestamp_ms", models.BigIntegerField(db_index=True)),
                ("soil", models.FloatField(help_text="MOI / Kelembapan tanah (%)")),
                ("temp", models.FloatField(help_text="temp / Suhu udara (°C)")),
                ("rh", models.FloatField(help_text="humidity / Kelembapan udara (%)")),
                ("pump_on", models.BooleanField(default=False)),
                ("ml_water", models.BooleanField(default=False)),
                ("ml_prob", models.FloatField(default=0.0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ["-timestamp_ms"]},
        ),
        migrations.CreateModel(
            name="SystemConfig",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("mode", models.CharField(default="manual", max_length=20)),
                ("seedling_stage", models.CharField(default="Flowering", max_length=80)),
                ("wet_limit", models.IntegerField(default=75)),
                ("pump_on", models.BooleanField(default=False)),
                ("pump_src", models.CharField(default="ml", max_length=20)),
                ("pump_start_ms", models.BigIntegerField(default=0)),
                ("pump_end_ms", models.BigIntegerField(default=0)),
                ("pump_soil0", models.FloatField(default=50.0)),
                ("pump_stop_at", models.IntegerField(blank=True, null=True)),
                ("schedules_json", models.TextField(default='[{"id":1,"time":"06:00","dur":8,"on":true},{"id":2,"time":"12:00","dur":8,"on":true},{"id":3,"time":"17:00","dur":8,"on":true}]')),
                ("esp_seen_ms", models.BigIntegerField(default=0)),
                ("dht_ok", models.BooleanField(default=True)),
                ("ml_streak", models.IntegerField(default=0)),
                ("ml_next_ms", models.BigIntegerField(default=0)),
                ("ml_runs", models.IntegerField(default=0)),
                ("ml_soil0", models.FloatField(default=0.0)),
                ("ml_locked", models.BooleanField(default=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
    ]
