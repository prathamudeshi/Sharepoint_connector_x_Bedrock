import os
import django
import sys
from django.db.models import Count

# Setup Django environment
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from connectors.models import SharePointFile

# Count distribution of parent_references
parents = SharePointFile.objects.values('parent_reference').annotate(count=Count('parent_reference')).order_by('-count')

print(f"Top 5 Parent References:")
for p in parents[:5]:
    print(f"Parent: {p['parent_reference']} - Count: {p['count']}")

# Check if any file has these parent references as their ID
for p in parents[:5]:
    parent_id = p['parent_reference']
    if parent_id:
        exists = SharePointFile.objects.filter(sharepoint_id=parent_id).exists()
        print(f"Parent ID {parent_id} exists as a file/folder in DB: {exists}")
