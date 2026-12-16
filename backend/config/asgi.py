import os

from django.core.asgi import get_asgi_application


os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
application = get_asgi_application()

from algorithms.analysis_jobs.jobs import start_analysis_worker

start_analysis_worker()
