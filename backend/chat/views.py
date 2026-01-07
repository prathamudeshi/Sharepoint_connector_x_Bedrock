from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.conf import settings
from connectors.gemini_service import GeminiService
from connectors.sharepoint_service import SharePointService
from connectors.models import SharePointFile
import logging

logger = logging.getLogger(__name__)

from rest_framework import status, permissions, authentication
from accounts.models import SharePointCredentials

# ... imports ...

class ChatView(APIView):
    authentication_classes = [authentication.TokenAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        """
        Payload:
        {
            "message": "User query",
            "history": [...], 
            "context_files": ["file_content_or_ref"]
        }
        """
        try:
            message = request.data.get("message")
            history = request.data.get("history", [])
            context_files = request.data.get("context_files", [])

            if not message:
                return Response({"error": "Message is required"}, status=status.HTTP_400_BAD_REQUEST)

            # Initialize Service
            llm_service = GeminiService()
            
            # Fetch content for selected files
            full_context = []
            processed_files_status = []

            if context_files:
                try:
                    sp_service = SharePointService(user=request.user)
                    
                    import io
                    import mimetypes

                    # Ensure common types are recognized
                    mimetypes.add_type("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx")
                    mimetypes.add_type("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx")
                    mimetypes.add_type("application/pdf", ".pdf")

                    # Filter valid files for fetching
                    valid_files_to_fetch = []
                    for file_obj in context_files:
                        if isinstance(file_obj, str):
                             logger.warning(f"Received string filename: {file_obj}. Expected object with ID/Url.")
                             continue
                        if not file_obj.get('id') and not file_obj.get('downloadUrl'):
                             continue
                        valid_files_to_fetch.append(file_obj)

                    # Ensure token is fresh BEFORE parallel execution to avoid race conditions
                    sp_service.get_token()

                    # Parallel Fetch
                    fetch_results = sp_service.fetch_files_parallel(valid_files_to_fetch)
                    
                    for res in fetch_results:
                        file_info = res['file_info']
                        content = res['content']
                        success = res['success']
                        file_name = file_info.get('name', 'Unknown')
                        
                        if not success:
                            error_msg = res.get('error', 'Download failed')
                            logger.error(f"Failed to fetch {file_name}: {error_msg}")
                            processed_files_status.append({"name": file_name, "status": "failed", "error": error_msg})
                            continue

                        # Content Processing
                        try:
                            lower_name = file_name.lower()
                            mime_type, _ = mimetypes.guess_type(file_name)
                            
                            # 1. Handle Office Documents (Text Extraction)
                            if lower_name.endswith('.docx'):
                                try:
                                    from docx import Document
                                    doc = Document(io.BytesIO(content))
                                    text_content = "\n".join([para.text for para in doc.paragraphs])
                                    full_context.append(f"Filename: {file_name} (Extracted Content)\n{text_content}")
                                    processed_files_status.append({"name": file_name, "status": "success"})
                                except Exception as docx_err:
                                    processed_files_status.append({"name": file_name, "status": "failed", "error": f"DOCX Error: {docx_err}"})
                                    
                            elif lower_name.endswith('.xlsx'):
                                try:
                                    import openpyxl
                                    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
                                    text_content = ""
                                    for sheet in wb.sheetnames:
                                        text_content += f"Sheet: {sheet}\n"
                                        ws = wb[sheet]
                                        for row in ws.iter_rows(values_only=True, max_row=50):
                                            text_content += "\t".join([str(c) if c is not None else "" for c in row]) + "\n"
                                    full_context.append(f"Filename: {file_name} (Extracted Content)\n{text_content}")
                                    processed_files_status.append({"name": file_name, "status": "success"})
                                except Exception as xlsx_err:
                                    processed_files_status.append({"name": file_name, "status": "failed", "error": f"XLSX Error: {xlsx_err}"})

                            # 2. Handle Native Supported Types (PDF, Images)
                            elif lower_name.endswith('.pdf') or (mime_type and mime_type.startswith('image/')):
                                if not mime_type:
                                    if lower_name.endswith('.pdf'): mime_type = 'application/pdf'
                                    elif lower_name.endswith('.jpg') or lower_name.endswith('.jpeg'): mime_type = 'image/jpeg'
                                    elif lower_name.endswith('.png'): mime_type = 'image/png'
                                    elif lower_name.endswith('.webp'): mime_type = 'image/webp'
                                
                                full_context.append({
                                    'mime_type': mime_type,
                                    'data': content
                                })
                                processed_files_status.append({"name": file_name, "status": "success"})

                            # 3. Fallback: Try decoding as plain text
                            else:
                                try:
                                    text_content = content.decode('utf-8', errors='ignore')
                                    full_context.append(f"Filename: {file_name}\nContent:\n{text_content}")
                                    processed_files_status.append({"name": file_name, "status": "success"})
                                except:
                                    processed_files_status.append({"name": file_name, "status": "failed", "error": "Unsupported format"})
                            
                        except Exception as process_e:
                             logger.error(f"Error processing {file_name}: {process_e}")
                             processed_files_status.append({"name": file_name, "status": "failed", "error": str(process_e)})

                except Exception as sp_e:
                    logger.error(f"Error fetching SharePoint context: {sp_e}")
                    # If the whole service init fails, we can't tell which files
                    processed_files_status = [{"name": "Global Error", "status": "failed", "error": str(sp_e)}]

            response_text = llm_service.generate_response(message, history, full_context)

            return Response({
                "response": response_text,
                "processed_files": processed_files_status
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error in ChatView: {str(e)}")
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class SharePointFilesView(APIView):
    authentication_classes = [authentication.TokenAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        try:
            logger.info(f"List/Search Files Triggered. User: {request.user}, ForceSync: {request.query_params.get('force_sync')}")
            folder_id = request.query_params.get('folder_id')
            search_query = request.query_params.get('search')
            
            # Auto-Sync if empty OR forced
            # Sync Logic
            force_sync = request.query_params.get('force_sync') == 'true'
            incremental_sync = request.query_params.get('sync') == 'true'
            
            # Auto-Sync if empty, OR if explicit sync requested
            if force_sync or incremental_sync or SharePointFile.objects.filter(user=request.user).count() == 0:
                 sp_service = SharePointService(user=request.user)
                 # Full sync only if forced, otherwise incremental
                 sp_service.sync_files(full_sync=force_sync)
            
            if search_query:
                files_qs = SharePointFile.objects.filter(
                    user=request.user, 
                    name__icontains=search_query
                )
            else:
                # If folder_id is missing, we need to find root files.
                # In Graph API, root folder usually has a specific ID, but children have parentReference.id
                # When we ingest root children, they have parentReference.id = <drive_id> or <root_id>.
                # This might be tricky because we don't know the exact root ID without querying or storing it.
                # Workaround: "root" alias might not work in local DB unless we resolve it.
                # However, top level files often have a parent_reference that matches the Drive Root ID.
                # Let's try to handle: if folder_id is None, fetch items where parent_reference is... wait.
                # How do we identify root in DB? 
                # Solution: When syncing, if we request root/delta, the items are children of root?
                # Actually, recursive delta returns ALL items.
                # We need a way to identify top-level.
                # Let's check what parent_reference looks like for root items.
                # Usually it is the Drive ID.
                # Only "folder" items have children.
                # For now, let's return all files if no folder_id, OR filter by parent_reference if provided.
                # If folder_id is provided, it is easy.
                # If folder_id is NOT provided (Initial Load), we show... what?
                # Existing logic: `list_files(folder_id=None)` -> `root/children`.
                # We might need to store the "Root Folder ID" in credentials or search for the item that IS the root?
                # No, root is not returned as an item usually in delta (sometimes it is).
                # Alternative: The client (Sidebar) passes `null` for root.
                # If we return ALL files, the tree view breaks?
                # Sidebar logic: `fetchFiles(folderId)`.
                # If we implement search, we ignore folder structure.
                # If not search, we need folder structure.
                
                # Hack for Root: 
                # Identify the "root" folder ID?
                # Or maybe we just return items that have `parent_reference` matching the Root ID.
                # But we don't have the Root ID easily. 
                # Let's use `sp_service.list_files(None)` (which hits API) ONE LAST TIME to get the Root ID? No, that defeats the purpose.
                # 
                # Better: When we user `sync_files`, we could identify the root?
                #
                # Let's assume for strict hierarchy we need `parent_reference`. 
                # But maybe we can filter by `parent_reference` being one of the existing folder IDs?
                # 
                # Let's look at the `Sidebar` logic. It renders a flat list of current folder.
                #
                # TEMP FIX: For root, we might have to just return the top-level items.
                # Top level items usually have a parent ID that is NOT in our DB as a file?
                # Or we can just use the SEARCH feature primarily, and for navigation...
                # 
                # Wait, the user asked for "Search Feature". 
                # Navigation is secondary, but I shouldn't break it.
                #
                # Let's try: If folder_id is provided, filter by it.
                # If NOT provided, we can default to: returning distinct parent_references?
                # Or just return everything for now? No, that's too many.
                # 
                # Let's fallback to API for navigation if we are unsure?
                # No, user wants Sync Engine.
                #
                # Observation: The `delta` response usually contains the Drive Root ID in `parentReference` of top items.
                # Ideally, we should have stored the Drive/Root ID.
                # 
                # Let's add a `sync_files` logic to fetch root ID?
                # 
                # Alternatively: Just return EVERYTHING for root? The Sidebar renders 50 items?
                # 
                # Let's use a trigger: If folder_id provided -> filter.
                # If NOT provided -> Return everything? (might be cleaner for first pass).
                # 
                # Let's refine: `parent_reference` is a string.
                # 
                # Let's implement Search first (priority).
                # For Navigation (else block):
                # if folder_id: filter(parent_reference=folder_id)
                # else: 
                #   # Try to find items where parent_reference is not pointing to any known folder in DB?
                #   # PROBABLY SLOW.
                #   # Let's just return all items limit 100?
                #   files_qs = SharePointFile.objects.filter(user=request.user)[:100]
                
                if folder_id:
                     files_qs = SharePointFile.objects.filter(user=request.user, parent_reference=folder_id)
                else:
                     # Root view: Try to guess root or return top 100.
                     # Better: Pass "root" string from frontend? 
                     # Only if we know the root ID.
                     # Let's fallback to API for ROOT listing if we really stick?
                     # No, let's just return the first 50 files/folders.
                     print("User: ", request.user)
                     print("User: ", request.user)
                     root_folder = SharePointFile.objects.filter(user=request.user, name="root").first()
                     if root_folder:
                         print("Root ID: ", root_folder.sharepoint_id)
                         files_qs = SharePointFile.objects.filter(user=request.user, parent_reference=root_folder.sharepoint_id)
                     else:
                         print("Root folder not found, returning default list")
                         files_qs = SharePointFile.objects.filter(user=request.user)[:50]

            files_data = []
            for f in files_qs:
                files_data.append({
                    'name': f.name,
                    'id': f.sharepoint_id,
                    'webUrl': f.web_url,
                    'downloadUrl': f.download_url,
                    'type': 'folder' if f.is_folder else 'file'
                })
                
            return Response({"files": files_data}, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error listing files: {str(e)}")
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
