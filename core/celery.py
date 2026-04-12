# core/celery.py
import os
from celery import Celery

# Tell Celery where Django settings are
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

# Create Celery app — name matches your project
app = Celery('core')

# Read config from Django settings
# CELERY_ prefix means Celery reads only CELERY_* settings
app.config_from_object('django.conf:settings', namespace='CELERY')

# Auto-discover tasks.py in all INSTALLED_APPS
app.autodiscover_tasks()