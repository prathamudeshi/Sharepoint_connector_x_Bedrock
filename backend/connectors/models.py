from django.db import models
from django.contrib.auth.models import User

class SharePointFile(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sharepoint_files')
    file_id = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    web_url = models.URLField(max_length=1000)
    download_url = models.URLField(max_length=1000, blank=True, null=True)
    mime_type = models.CharField(max_length=100, blank=True, null=True)
    size = models.BigIntegerField(default=0)
    
    # Metadata for RAG
    created_time = models.DateTimeField(null=True, blank=True)
    last_modified_time = models.DateTimeField(null=True, blank=True)
    
    # Sync State
    parent_reference = models.JSONField(default=dict, blank=True) # To reconstruct paths
    is_folder = models.BooleanField(default=False)
    
    last_synced_at = models.DateTimeField(auto_now=True)
    
    # RAG Fields
    content_text = models.TextField(blank=True, null=True)
    chunks = models.JSONField(default=list, blank=True) # List of {text, embedding_id, metadata}
    processing_status = models.CharField(
        max_length=20, 
        choices=[('pending', 'Pending'), ('processing', 'Processing'), ('completed', 'Completed'), ('failed', 'Failed')],
        default='pending'
    )
    error_message = models.TextField(blank=True, null=True)

    def __str__(self):
        return self.name

class SyncState(models.Model):
    """Stores the delta token for the user's drive"""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='sharepoint_sync_state')
    delta_token = models.TextField(blank=True, null=True)
    last_synced_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Sync State for {self.user.username}"

