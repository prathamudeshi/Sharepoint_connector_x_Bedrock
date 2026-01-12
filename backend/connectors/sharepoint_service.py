import requests
import msal
import os
from dotenv import load_dotenv

load_dotenv()

from django.utils import timezone
from accounts.msal_client import get_msal_app
import logging

logger = logging.getLogger('connectors')

class SharePointService:
    """
    Connects to Microsoft SharePoint via Microsoft Graph API.
    """
    def __init__(self, user):
        self.user = user
        try:
            self.creds = user.sharepoint_credentials
        except Exception:
            raise Exception("User does not have SharePoint credentials linked.")

        self.access_token = self.creds.access_token

    def _authenticate(self):
        # Refresh the token using the refresh_token
        refresh_token = self.creds.refresh_token
        if not refresh_token:
            raise Exception("No refresh token available.")
            
        app = get_msal_app()
        result = app.acquire_token_by_refresh_token(
            refresh_token,
            scopes=["User.Read", "Files.Read"]
        )
        
        if "access_token" in result:
             self.access_token = result["access_token"]
             # Update DB
             self.creds.access_token = result["access_token"]
             if "refresh_token" in result:
                 self.creds.refresh_token = result["refresh_token"]
             
             # Update expiry if provided (simplified)
             self.creds.save()
        else:
             raise Exception(f"Failed to refresh token: {result.get('error_description')}")
    
    def get_token(self):
        # Check if token is expired or close to expiring (buffer of 5 mins)
        if not self.creds.expires_at or self.creds.expires_at <= timezone.now() + timezone.timedelta(minutes=5):
            print("DEBUG: Token expired or expiring soon. Refreshing...")
            self._authenticate()
        return self.access_token

    def get_headers(self):
        return {
            "Authorization": f"Bearer {self.get_token()}",
            "Content-Type": "application/json"
        }

    def list_files(self, folder_id=None):
        """
        Lists files and folders from the user's personal drive (Live Fetch).
        If folder_id is provided, lists children of that folder.
        """
        if folder_id:
             endpoint = f"https://graph.microsoft.com/v1.0/me/drive/items/{folder_id}/children"
        else:
             endpoint = "https://graph.microsoft.com/v1.0/me/drive/root/children"
        
        logger.info(f"SharePoint Call | Operation: ListFiles | Endpoint: {endpoint}")
        response = requests.get(endpoint, headers=self.get_headers())
        if response.status_code == 200:
            data = response.json()
            items = []
            for item in data.get('value', []):
                is_file = 'file' in item
                is_folder = 'folder' in item
                
                if is_file or is_folder:
                    items.append({
                        'name': item['name'],
                        'id': item['id'],
                        'webUrl': item['webUrl'],
                        'downloadUrl': item.get('@microsoft.graph.downloadUrl'),
                        'type': 'folder' if is_folder else 'file'
                    })
            return items
        else:
            print(f"Error listing items: {response.text}")
            return []

    
    def sync_files(self):
        """
        Synchronizes files using Delta Query.
        Handles both initial sync (no token) and incremental sync.
        """
        from .models import SharePointFile, SyncState
        from django.utils.dateparse import parse_datetime
        
        # Get or create sync state
        sync_state, _ = SyncState.objects.get_or_create(user=self.user)
        delta_token = sync_state.delta_token
        
        # Build URL
        if delta_token:
            endpoint = f"https://graph.microsoft.com/v1.0/me/drive/root/delta?token={delta_token}"
        else:
            endpoint = "https://graph.microsoft.com/v1.0/me/drive/root/delta"
            
        has_more = True
        while has_more:
            logger.info(f"SharePoint Call | Operation: SyncDelta | Endpoint: {endpoint}")
            response = requests.get(endpoint, headers=self.get_headers())
            
            if response.status_code == 410:
                # Token expired/invalid - reset sync
                print("DEBUG: Delta token expired. Resetting sync.")
                sync_state.delta_token = None
                sync_state.save()
                return self.sync_files()
                
            if response.status_code != 200:
                print(f"Error syncing files: {response.text}")
                return
                
            data = response.json()
            
            for item in data.get('value', []):
                file_id = item.get('id')
                if not file_id: continue
                
                # Check if deleted
                if 'deleted' in item:
                    SharePointFile.objects.filter(user=self.user, file_id=file_id).delete()
                    continue
                
                # Filter for files/folders only
                is_folder = 'folder' in item
                is_file = 'file' in item
                
                if not is_folder and not is_file:
                    continue
                    
                # Update/Create
                defaults = {
                    'name': item.get('name'),
                    'web_url': item.get('webUrl'),
                    'parent_reference': item.get('parentReference', {}),
                    'is_folder': is_folder,
                    'created_time': parse_datetime(item.get('createdDateTime')),
                    'last_modified_time': parse_datetime(item.get('lastModifiedDateTime')),
                    'size': item.get('size', 0),
                }
                
                if is_file:
                    defaults['mime_type'] = item.get('file', {}).get('mimeType')
                    defaults['download_url'] = item.get('@microsoft.graph.downloadUrl')
                
                SharePointFile.objects.update_or_create(
                    user=self.user,
                    file_id=file_id,
                    defaults=defaults
                )
                
            # Pagination
            if '@odata.nextLink' in data:
                endpoint = data['@odata.nextLink']
            elif '@odata.deltaLink' in data:
                # Done with this batch, save delta token
                sync_state.delta_token = data['@odata.deltaLink'].split('token=')[-1] # Extract token if needed, or store full url? 
                # Actually deltaLink is a full URL, but sometimes it's just the token param.
                # Use careful parsing or store whatever Graph gives.
                # Graph gives full URL in @odata.deltaLink. 
                # But our logic reconstructs URL based on token presence.
                # Let's just store the full URL or extract the token?
                # The documentation says query param 'token'.
                # Let's try to extract it, or change logic to store full delta url.
                # For safety, I'll store the token value if present, else empty.
                import urllib.parse
                parsed = urllib.parse.urlparse(data['@odata.deltaLink'])
                qs = urllib.parse.parse_qs(parsed.query)
                token = qs.get('token', [None])[0]
                sync_state.delta_token = token
                sync_state.save()
                has_more = False
            else:
                has_more = False

    def get_file_content(self, file_id=None, download_url=None):
        """
        Downloads file content. 
        If download_url is provided (from list_files), use it.
        Otherwise, fetch the item to get the URL first.
        """
        if not download_url and file_id:
             # Fetch item metadata to get download URL
             endpoint = f"https://graph.microsoft.com/v1.0/me/drive/items/{file_id}"
             logger.info(f"SharePoint Call | Operation: GetItem | Endpoint: {endpoint}")
             resp = requests.get(endpoint, headers=self.get_headers())
             if resp.status_code == 200:
                 download_url = resp.json().get('@microsoft.graph.downloadUrl')
        
        if download_url:
            # Download the actual content
            # Note: For large files, stream it. For this demo, we assume small text/pdfs.
            logger.info(f"SharePoint Call | Operation: DownloadContent | URL: {download_url[:50]}...")
            file_resp = requests.get(download_url)
            if file_resp.status_code == 200:
                # We need to handle different file types. 
                # For now, we return binary, and let the caller handle parsing (e.g. PDF vs Text)
                return file_resp.content
        
        return None
