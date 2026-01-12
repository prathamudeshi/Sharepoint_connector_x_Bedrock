import time
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from connectors.models import SharePointFile
from connectors.rag_service import RagService

class Command(BaseCommand):
    help = 'Processes pending SharePoint files (download, extract, chunk)'

    def add_arguments(self, parser):
        parser.add_argument('username', type=str, help='Username to process files for')
        parser.add_argument('--limit', type=int, default=10, help='Number of files to process')
        parser.add_argument('--file', type=str, help='Specific filename to process (optional)')
        parser.add_argument('--reset', action='store_true', help='Force re-processing of valid files')

    def handle(self, *args, **options):
        username = options['username']
        limit = options['limit']
        file_name = options.get('file')
        reset = options.get('reset')
        
        try:
            user = User.objects.get(username=username)
            service = RagService(user=user)
            
            qs = SharePointFile.objects.filter(user=user)
            
            if file_name:
                qs = qs.filter(name__icontains=file_name)
                self.stdout.write(f"Targeting specific file matching: {file_name}")
            else:
                qs = qs.filter(processing_status__in=['pending', 'failed'])

            count = qs.count()
            self.stdout.write(f"Found {count} candidate files.")
            
            if reset:
                updated = qs.update(processing_status='pending')
                self.stdout.write(f"Reset {updated} files to 'pending'.")
                # Refresh queryset after update if we want to proceed with processing immediately
                if file_name:
                     qs = SharePointFile.objects.filter(user=user, name__icontains=file_name)
                else:
                     qs = SharePointFile.objects.filter(user=user, processing_status='pending')

            files_to_process = qs[:limit]
            self.stdout.write(f"Starting processing for user: {username}, Limit: {limit}, Batch size: {len(files_to_process)}")
            
            processed_count = 0
            for file_obj in files_to_process:
                self.stdout.write(f"Processing {file_obj.name}...")
                service.process_file(file_obj)
                processed_count += 1
                # Sleep to avoid Rate Limits (Gemini Free Tier is 15 RPM, so 4s delay = 15 RPM max)
                time.sleep(4)
            
            self.stdout.write(self.style.SUCCESS(f"Processed {processed_count} files."))
            
        except User.DoesNotExist:
            self.stdout.write(self.style.ERROR(f"User {username} not found"))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error during processing: {str(e)}"))
