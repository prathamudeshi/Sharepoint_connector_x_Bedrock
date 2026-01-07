import os
import django
import sys

# Setup Django environment
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from connectors.models import SharePointFile

files = SharePointFile.objects.all()[:20]
print(f"Total files: {SharePointFile.objects.count()}")
for f in files:
    print(f"Name: {f.name}, Parent Ref: {f.parent_reference}, IsFolder: {f.is_folder}")
