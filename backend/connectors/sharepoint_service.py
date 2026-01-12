import logging
import requests
import msal
import os
from dotenv import load_dotenv
import io
import mimetypes
from docx import Document
import openpyxl

load_dotenv()

logger = logging.getLogger(__name__)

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
            logger.info("Token expired or expiring soon. Refreshing...")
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
            logger.debug(f"Graph API Response for list_files: Found {len(data.get('value', []))} items")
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

            logger.info(f"Listed {len(items)} files/folders from SharePoint.")
            return items
        else:
            logger.error(f"Error listing items: {response.text}")
            return []

    def get_file_content(self, file_id=None, download_url=None):
        """
        Downloads file content. 
        If download_url is provided (from list_files), use it.
        Otherwise, fetch the item to get the URL first.
        """
        if not download_url and file_id:
             # Fetch item metadata to get download URL
             endpoint = f"https://graph.microsoft.com/v1.0/me/drive/items/{file_id}"
             resp = requests.get(endpoint, headers=self.get_headers())
             if resp.status_code == 200:
                 download_url = resp.json().get('@microsoft.graph.downloadUrl')
        
        if download_url:
            # Download the actual content
            # Note: For large files, stream it. For this demo, we assume small text/pdfs.
            file_resp = requests.get(download_url)
            if file_resp.status_code == 200:
                # We need to handle different file types. 
                # For now, we return binary, and let the caller handle parsing (e.g. PDF vs Text)
                return file_resp.content
        
        return None

    def extract_text(self, filename, content):
        """
        Extracts text from binary content based on filename extension.
        """
        lower_name = filename.lower() if filename else ""
        
        try:
            if lower_name.endswith('.docx'):
                doc = Document(io.BytesIO(content))
                return "\n".join([para.text for para in doc.paragraphs])
                
            elif lower_name.endswith('.xlsx'):
                wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
                text_content = ""
                for sheet in wb.sheetnames:
                    text_content += f"Sheet: {sheet}\n"
                    ws = wb[sheet]
                    for row in ws.iter_rows(values_only=True, max_row=50):
                        text_content += "\t".join([str(c) if c is not None else "" for c in row]) + "\n"
                return text_content
                
            elif lower_name.endswith('.pdf'):
                # Basic PDF text extraction if needed, or return None to let Gemini handle it natively
                # Gemini handles PDF natively. Text extraction is fallback.
                # For Agent, we need text to feed into context window as "OBSERVATION".
                # So we MUST extract text.
                try:
                    import pypdf
                    pdf = pypdf.PdfReader(io.BytesIO(content))
                    text = ""
                    for page in pdf.pages:
                        extracted = page.extract_text()
                        if extracted:
                            text += extracted + "\n"
                    
                    # If empty text, might be scanned PDF
                    if not text.strip():
                        from connectors.gemini_service import GeminiService
                        gs = GeminiService()
                        return f"[OCR/Image Description]: {gs.describe_image(content, 'application/pdf')}"
                        
                    return text
                except ImportError:
                    return "PDF extraction requires pypdf. Please install it."
                except Exception as e:
                    return f"PDF Error: {str(e)}"

            elif lower_name.endswith(('.jpg', '.jpeg', '.png')):
                from connectors.gemini_service import GeminiService
                gs = GeminiService()
                mime_type = mimetypes.guess_type(filename)[0] or 'image/jpeg'
                return f"[Image Description]: {gs.describe_image(content, mime_type)}"

            else:
                # Try plain text
                return content.decode('utf-8', errors='ignore')
        except Exception as e:
            return f"Error extracting text from {filename}: {str(e)}"


    def sync_files(self, full_sync=False):
        """
        Synchronizes files using Microsoft Graph Delta Query.
        """
        logger.info(f"Starting Sync Process... (Full Sync: {full_sync})")
        
        # Safety Check: If we have no files locally, we MUST ignore the delta token 
        # to force a full re-sync. Otherwise we only get changes since the last token.
        local_count = SharePointFile.objects.filter(user=self.user).count()
        logger.debug(f"Local file count: {local_count}")
        
        if local_count == 0 and self.creds.delta_token:
            logger.warning("Local DB is empty but Delta Token exists. Flushing token to force full sync.")
            self.creds.delta_token = None
            self.creds.save()
            full_sync = True # Ensure we treat it as full sync

        delta_url = self.creds.delta_token
        
        if full_sync:
            logger.info("Full Sync requested. Deleting all local files.")
            SharePointFile.objects.filter(user=self.user).delete()
            endpoint = "https://graph.microsoft.com/v1.0/me/drive/root/delta"
        elif delta_url:
            logger.debug("Using existing Delta Token.")
            endpoint = delta_url
        else:
            logger.info("No Delta Token found. Starting Initial Sync.")
            endpoint = "https://graph.microsoft.com/v1.0/me/drive/root/delta"
            
        has_more = True
        page_count = 0
        total_items_processed = 0
        
        while has_more:
            page_count += 1
            logger.debug(f"Fetching Page {page_count}... Url: {endpoint}")
            
            try:
                response = requests.get(endpoint, headers=self.get_headers())
                if response.status_code != 200:
                    logger.error(f"Sync failed. Status: {response.status_code}, Response: {response.text}")
                    return False
                    
                data = response.json()
                items = data.get('value', [])
                count = len(items)
                logger.debug(f"Page {page_count} received {count} items.")
                
                with transaction.atomic():
                    for item in items:
                        item_id = item.get('id')
                        total_items_processed += 1
                        
                        if 'deleted' in item:
                            logger.debug(f"Processing DELETE for {item_id} (Name: {item.get('name', 'Unknown')})")
                            deleted_count, _ = SharePointFile.objects.filter(sharepoint_id=item_id, user=self.user).delete()
                            logger.debug(f"Deleted {deleted_count} rows from DB.")
                            continue
                            
                        is_file = 'file' in item
                        is_folder = 'folder' in item
                        
                        if not (is_file or is_folder):
                            # logger.debug(f"Skipping non-file/folder item: {item_id}")
                            continue
                            
                        name = item.get('name')
                        web_url = item.get('webUrl')
                        download_url = item.get('@microsoft.graph.downloadUrl')
                        parent_ref = item.get('parentReference', {})
                        parent_id = parent_ref.get('id')
                        
                        # logger.debug(f"Upserting {name} ({item_id})")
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
                    logger.debug("Next Link found, continuing to next page...")
                elif '@odata.deltaLink' in data:
                    self.creds.delta_token = data['@odata.deltaLink']
                    self.creds.save()
                    has_more = False
                    logger.info(f"Sync Complete. Processed {total_items_processed} items. Delta Token Updated.")
                else:
                    logger.warning("No nextLink or deltaLink found. Stopping.")
                    has_more = False
                    
            except Exception as e:
                logger.error(f"EXCEPTION during sync: {str(e)}")
                return False
                
        return True

    def search_files(self, query):
        """
        Searches for files in the user's drive using Microsoft Graph API.
        """
        # Encode query to address spaces/special chars if needed, though requests handles basic params.
        # But here it is part of the URL path so manual encoding or careful string formatting is good.
        # Actually requests params is better but Graph uses function syntax `search(q='...')`.
        # We'll stick to f-string but ensure simple sanitization if needed. 
        # For now, simplistic f-string as it's internal trusted use.
        
        endpoint = "https://graph.microsoft.com/v1.0/me/drive/root/search(q='{}')".format(query)
        
        response = requests.get(endpoint, headers=self.get_headers())
        
        if response.status_code == 200:
            data = response.json()
            items = []
            for item in data.get('value', []):
                # Only include files or folders
                if 'file' in item or 'folder' in item:
                    items.append({
                        'name': item.get('name'),
                        'id': item.get('id'),
                        'webUrl': item.get('webUrl'),
                        'downloadUrl': item.get('@microsoft.graph.downloadUrl'),
                        'createdDateTime': item.get('createdDateTime'),
                        'lastModifiedDateTime': item.get('lastModifiedDateTime'),
                        'size': item.get('size'),
                        'createdBy': item.get('createdBy', {}).get('user', {}).get('displayName'),
                        'mimeType': item.get('file', {}).get('mimeType')
                    })
            return items
        else:
            logger.error(f"Error searching files: {response.text}")
            return []
