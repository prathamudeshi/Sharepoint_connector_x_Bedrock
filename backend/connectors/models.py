from django.db import models
from django.contrib.auth.models import User

# Create your models here.

class SharePointFile(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sharepoint_files')
    sharepoint_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=255)
    parent_reference = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    web_url = models.URLField(max_length=1000)
    download_url = models.URLField(max_length=2000, null=True, blank=True)
    is_folder = models.BooleanField(default=False)
    mime_type = models.CharField(max_length=100, null=True, blank=True)
    last_modified = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        unique_together = ('sharepoint_id', 'user')

    def __str__(self):
        return self.name
