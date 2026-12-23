from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="TableroFavorito",
            fields=[
                ("usuario", models.OneToOneField(on_delete=models.CASCADE, primary_key=True,
                    related_name="+", serialize=False, to=settings.AUTH_USER_MODEL)),
                ("tarjetas", models.TextField()),
            ],
        ),
    ]
