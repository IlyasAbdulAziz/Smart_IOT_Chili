import os
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "smart_chili.settings")
application = get_wsgi_application()

if os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or os.environ.get("VERCEL"):
    try:
        from django.core.management import call_command
        call_command("migrate", interactive=False, verbosity=0)
    except Exception:
        pass
