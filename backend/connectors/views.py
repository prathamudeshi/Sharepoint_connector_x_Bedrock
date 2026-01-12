from rest_framework import status, permissions, authentication
from rest_framework.views import APIView
from rest_framework.response import Response
from .models import SharePointFile, SyncState
from django.utils import timezone

class SyncStatusView(APIView):
    authentication_classes = [authentication.TokenAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        
        total_files = SharePointFile.objects.filter(user=user).count()
        processed = SharePointFile.objects.filter(user=user, processing_status='completed').count()
        failed = SharePointFile.objects.filter(user=user, processing_status='failed').count()
        pending = SharePointFile.objects.filter(user=user, processing_status='pending').count()
        processing = SharePointFile.objects.filter(user=user, processing_status='processing').count()
        
        last_sync = None
        sync_state = SyncState.objects.filter(user=user).first()
        if sync_state:
            # We don't have a specific 'last_synced' timestamp in SyncState yet, 
            # usually we infer it or add it. For now, let's use the most recently modified file's sync time or just 'Unknown'
            # Or better, add 'last_synced_at' to SyncState in a future migration.
            # For this iteration, let's just return counts.
            pass
            
        return Response({
            "total_files": total_files,
            "processed": processed,
            "failed": failed,
            "pending": pending,
            "processing": processing,
            "status": "idle" # TODO: Track active sync jobs
        })
