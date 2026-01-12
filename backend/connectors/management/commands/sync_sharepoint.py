from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from connectors.sharepoint_service import SharePointService
from connectors.models import SharePointFile

class Command(BaseCommand):
    help = 'Synchronizes SharePoint files for a given user'

    def add_arguments(self, parser):
        parser.add_argument('username', type=str, nargs='?', help='Username to sync files for')

    def handle(self, *args, **options):
        username = options['username']
        
        if not username:
             # Try to find a user automatically
             user = User.objects.first()
             if not user:
                 self.stdout.write(self.style.ERROR("No users found in database."))
                 return
             if User.objects.count() > 1:
                 self.stdout.write(self.style.WARNING(f"No username provided. Defaulting to first user: {user.username}"))
             username = user.username
        
        try:
            user = User.objects.get(username=username)
            self.stdout.write(f"Starting sync for user: {username}")
            
            service = SharePointService(user=user)
            service.sync_files()
            
            count = SharePointFile.objects.filter(user=user).count()
            self.stdout.write(self.style.SUCCESS(f"Sync complete. Total files in DB: {count}"))
            
        except User.DoesNotExist:
            self.stdout.write(self.style.ERROR(f"User {username} not found"))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error during sync: {str(e)}"))
