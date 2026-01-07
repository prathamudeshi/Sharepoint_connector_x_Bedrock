import requests
import msal
import os
from dotenv import load_dotenv

load_dotenv()

from django.utils import timezone
from accounts.msal_client import get_msal_app
from connectors.models import SharePointFile
from django.db import transaction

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
             # print(f"DEBUG: MSAL Result keys: {result.keys()}")
             # print(f"DEBUG: Expires in: {result.get('expires_in')}")
             
             self.access_token = result["access_token"]
             if "refresh_token" in result:
                 self.creds.refresh_token = result["refresh_token"]
             
             if "expires_in" in result:
                 self.creds.expires_at = timezone.now() + timezone.timedelta(seconds=result["expires_in"])
             else:
                 print("WARN: 'expires_in' not found in MSAL result. Token expiry not updated.")
             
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
        Lists files and folders from the user's personal drive.
        If folder_id is provided, lists children of that folder.
        """
        if folder_id:
             endpoint = f"https://graph.microsoft.com/v1.0/me/drive/items/{folder_id}/children"
        else:
             endpoint = "https://graph.microsoft.com/v1.0/me/drive/root/children"
        
        response = requests.get(endpoint, headers=self.get_headers())
        if response.status_code == 200:
            data = response.json()
            print(f"DEBUG: Graph API Response: {data}")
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
            print(f"DEBUG: Found {len(items)} items")
            return items
        else:
            print(f"Error listing items: {response.text}")
            return []

    def get_file_content(self, file_id=None, download_url=None, retries=3):
        """
        Downloads file content. 
        If download_url is provided (from list_files), use it.
        Otherwise, fetch the item to get the URL first.
        """
        import time
        
        last_exception = None
        
        for attempt in range(retries):
            try:
                if not download_url and file_id:
                     # Fetch item metadata to get download URL
                     endpoint = f"https://graph.microsoft.com/v1.0/me/drive/items/{file_id}"
                     resp = requests.get(endpoint, headers=self.get_headers())
                     if resp.status_code == 200:
                         download_url = resp.json().get('@microsoft.graph.downloadUrl')
                
                if download_url:
                    # Download the actual content
                    file_resp = requests.get(download_url)
                    if file_resp.status_code == 200:
                        return file_resp.content
                    elif file_resp.status_code in [429, 500, 502, 503, 504]:
                        # Retryable status codes
                         raise Exception(f"HTTP {file_resp.status_code}")
                    else:
                        print(f"Failed to download {file_id}. Status: {file_resp.status_code}")
                        return None
            except Exception as e:
                last_exception = e
                print(f"Attempt {attempt + 1} failed for file {file_id}: {str(e)}")
                if attempt < retries - 1:
                    time.sleep(2 ** attempt) # Exponential backoff: 1s, 2s, 4s...
                    
        print(f"All retries failed for file {file_id}. Last error: {last_exception}")
        return None

    def fetch_files_parallel(self, files_list, max_workers=5):
        """
        Fetches multiple files in parallel.
        files_list: List of dicts with 'id', 'name', 'downloadUrl'
        """
        import concurrent.futures
        
        results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            # map future to file info
            future_to_file = {
                executor.submit(self.get_file_content, f.get('id'), f.get('downloadUrl')): f
                for f in files_list
            }
            
            for future in concurrent.futures.as_completed(future_to_file):
                file_info = future_to_file[future]
                try:
                    content = future.result()
                    results.append({
                        "file_info": file_info,
                        "content": content,
                        "success": content is not None
                    })
                except Exception as exc:
                    print(f"Exception fetching {file_info.get('name')}: {exc}")
                    results.append({
                        "file_info": file_info,
                        "content": None,
                        "success": False,
                        "error": str(exc)
                    })
        return results

    def sync_files(self, full_sync=False):
        """
        Synchronizes files using Microsoft Graph Delta Query.
        """
        print(f"DEBUG: Starting Sync Process... (Full Sync: {full_sync})")
        
        # Safety Check: If we have no files locally, we MUST ignore the delta token 
        # to force a full re-sync. Otherwise we only get changes since the last token.
        local_count = SharePointFile.objects.filter(user=self.user).count()
        print(f"DEBUG: Local file count: {local_count}")
        
        if local_count == 0 and self.creds.delta_token:
            print("DEBUG: Local DB is empty but Delta Token exists. Flushing token to force full sync.")
            self.creds.delta_token = None
            self.creds.save()
            full_sync = True # Ensure we treat it as full sync

        delta_url = self.creds.delta_token
        
        if full_sync:
            print("DEBUG: Full Sync requested. Deleting all local files.")
            SharePointFile.objects.filter(user=self.user).delete()
            endpoint = "https://graph.microsoft.com/v1.0/me/drive/root/delta"
        elif delta_url:
            print("DEBUG: Using existing Delta Token.")
            endpoint = delta_url
        else:
            print("DEBUG: No Delta Token found. Starting Initial Sync.")
            endpoint = "https://graph.microsoft.com/v1.0/me/drive/root/delta"
            
        has_more = True
        page_count = 0
        total_items_processed = 0
        
        while has_more:
            page_count += 1
            print(f"DEBUG: Fetching Page {page_count}... Url: {endpoint}")
            
            try:
                response = requests.get(endpoint, headers=self.get_headers())
                if response.status_code != 200:
                    print(f"ERROR: Sync failed. Status: {response.status_code}, Response: {response.text}")
                    return False
                    
                data = response.json()
                items = data.get('value', [])
                count = len(items)
                print(f"DEBUG: Page {page_count} received {count} items.")
                
                with transaction.atomic():
                    for item in items:
                        item_id = item.get('id')
                        total_items_processed += 1
                        
                        if 'deleted' in item:
                            print(f"DEBUG: Processing DELETE for {item_id} (Name: {item.get('name', 'Unknown')})")
                            deleted_count, _ = SharePointFile.objects.filter(sharepoint_id=item_id, user=self.user).delete()
                            print(f"DEBUG: Deleted {deleted_count} rows from DB.")
                            continue
                            
                        is_file = 'file' in item
                        is_folder = 'folder' in item
                        
                        if not (is_file or is_folder):
                            # print(f"DEBUG: Skipping non-file/folder item: {item_id}")
                            continue
                            
                        name = item.get('name')
                        web_url = item.get('webUrl')
                        download_url = item.get('@microsoft.graph.downloadUrl')
                        parent_ref = item.get('parentReference', {})
                        parent_id = parent_ref.get('id')
                        
                        # print(f"DEBUG: Upserting {name} ({item_id})")
                        SharePointFile.objects.update_or_create(
                            sharepoint_id=item_id,
                            user=self.user,
                            defaults={
                                'name': name,
                                'parent_reference': parent_id,
                                'web_url': web_url,
                                'download_url': download_url,
                                'is_folder': is_folder,
                                'mime_type': item.get('file', {}).get('mimeType'),
                                'last_modified': item.get('lastModifiedDateTime')
                            }
                        )
                
                if '@odata.nextLink' in data:
                    endpoint = data['@odata.nextLink']
                    print("DEBUG: Next Link found, continuing to next page...")
                elif '@odata.deltaLink' in data:
                    self.creds.delta_token = data['@odata.deltaLink']
                    self.creds.save()
                    has_more = False
                    print(f"DEBUG: Sync Complete. Processed {total_items_processed} items. Delta Token Updated.")
                else:
                    print("WARN: No nextLink or deltaLink found. Stopping.")
                    has_more = False
                    
            except Exception as e:
                print(f"EXCEPTION during sync: {str(e)}")
                return False
                
        return True
