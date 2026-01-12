import io
import logging
import mimetypes
from .models import SharePointFile
from .sharepoint_service import SharePointService

logger = logging.getLogger(__name__)

class RagService:
    def __init__(self, user):
        self.user = user
        self.sp_service = SharePointService(user)

    def process_pending_files(self, limit=10):
        """Processes a batch of pending files."""
        files = SharePointFile.objects.filter(user=self.user, processing_status='pending', is_folder=False)[:limit]
        processed_count = 0
        
        for file in files:
            try:
                self.process_file(file)
                processed_count += 1
            except Exception as e:
                logger.error(f"Failed to process file {file.name}: {e}")
                file.processing_status = 'failed'
                file.error_message = str(e)
                file.save()
                
        return processed_count

    def process_file(self, file_obj: SharePointFile):
        """Downloads, extracts, chunks, and saves file content."""
        logger.info(f"Processing file: {file_obj.name}")
        file_obj.processing_status = 'processing'
        file_obj.save()

        try:
            # 1. Download Content
            content = self.sp_service.get_file_content(file_id=file_obj.file_id)
            if not content:
                raise Exception("Could not download file content")
            
            # 2. Extract Text
            text = self.extract_text(content, file_obj.name, file_obj.mime_type)
            file_obj.content_text = text
            
            # 3. Chunk Text
            chunks = self.chunk_text(text)
            
            # 4. Generate Embeddings & Store in Vector DB
            from .gemini_service import GeminiService
            from .vector_store import VectorStore
            
            gemini = GeminiService()
            vs = VectorStore()
            
            documents = []
            metadatas = []
            ids = []
            embeddings = []
            
            chunk_data = [] # For local DB (optional backup/reference)

            import time
            for i, chunk in enumerate(chunks):
                # Sleep to respect rate limits (Gemini Free Tier ~15 RPM)
                # 2 seconds per chunk ensures we don't burst the limit.
                if i > 0: time.sleep(2)

                # Generate embedding
                embedding = gemini.embed_text(chunk)
                if not embedding:
                    logger.warning(f"Failed to embed chunk {i} of {file_obj.name}")
                    continue
                    
                chunk_id = f"{file_obj.file_id}_{i}"
                
                documents.append(chunk)
                metadatas.append({
                    "source": file_obj.name,
                    "file_id": file_obj.file_id,
                    "user_id": self.user.id,
                    "chunk_index": i
                })
                ids.append(chunk_id)
                embeddings.append(embedding)
                
                chunk_data.append({
                    "index": i,
                    "text": chunk,
                    "embedding_id": chunk_id,
                    "metadata": metadatas[-1]
                })

            # Batch add to Vector Store
            # Batch add to Vector Store
            if documents:
                try:
                    vs.add_documents(documents, metadatas, ids, embeddings)
                    # Verify immediately
                    test_get = vs.get(ids=[ids[0]])
                    if test_get['ids']:
                        logger.info(f"VERIFIED: Chunk {ids[0]} exists in DB.")
                    else:
                        logger.error(f"CRITICAL: Chunk {ids[0]} was NOT found after upsert!")
                except Exception as e:
                    logger.error(f"Vector Store Upsert Failed: {e}")
            
            file_obj.chunks = chunk_data
            file_obj.processing_status = 'completed'
            file_obj.save()
            logger.info(f"Successfully processed {file_obj.name}")

        except Exception as e:
            logger.error(f"Error processing {file_obj.name}: {e}")
            raise e

    def extract_text(self, content: bytes, filename: str, mime_type: str = None) -> str:
        """Extracts text from binary content based on file type."""
        lower_name = filename.lower()
        if not mime_type:
             mime_type, _ = mimetypes.guess_type(filename)
             
        text_content = ""
        
        try:
            if lower_name.endswith('.docx'):
                from docx import Document
                doc = Document(io.BytesIO(content))
                text_content = "\n".join([para.text for para in doc.paragraphs])
                
            elif lower_name.endswith('.xlsx'):
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
                parts = []
                for sheet in wb.sheetnames:
                    parts.append(f"Sheet: {sheet}")
                    ws = wb[sheet]
                    for row in ws.iter_rows(values_only=True, max_row=500): # Limit rows for safety
                        parts.append("\t".join([str(c) if c is not None else "" for c in row]))
                text_content = "\n".join(parts)
                
            elif lower_name.endswith('.pdf'):
                import pypdf
                try:
                    reader = pypdf.PdfReader(io.BytesIO(content))
                    text_content = "\n".join([page.extract_text() for page in reader.pages]).strip()
                except Exception:
                    text_content = ""

                # Fallback for Scanned PDFs (empty text)
                if not text_content:
                    logger.info(f"PDF {filename} is empty/scanned. Using Gemini Vision.")
                    from .gemini_service import GeminiService
                    gemini = GeminiService()
                    # Resuse describe_image which handles generic file data + mime_type
                    text_content = gemini.describe_image(content, "application/pdf")
                    if not text_content:
                         text_content = f"[Scanned PDF: {filename} - No text extracted]"
            
            elif lower_name.endswith(('.txt', '.md', '.csv', '.json', '.xml', '.yaml', '.yml', '.py', '.js', '.ts', '.html', '.css')):
                text_content = content.decode('utf-8', errors='ignore')
            
            elif lower_name.endswith(('.one', '.onetoc2', '.zip', '.exe', '.dll')):
                # Binary formats we definitely can't parse easily
                logger.info(f"Skipping binary/unsupported file: {filename}")
                return "" # Return empty string to signal no text
                
            elif mime_type and mime_type.startswith('image/'):
                 # Use Gemini Vision for images
                 logger.info(f"Using Gemini Vision for: {filename}")
                 from .gemini_service import GeminiService
                 gemini = GeminiService()
                 text_content = gemini.describe_image(content, mime_type)
                 if not text_content:
                     text_content = f"[Image: {filename}]"
            
            elif mime_type and mime_type.startswith('text/'):
                text_content = content.decode('utf-8', errors='ignore')
                
            else:
                # Unsupported format or binary
                logger.warning(f"Unsupported format: {filename} ({mime_type})")
                text_content = "" # Don't return error string as content, just empty.
                
        except Exception as e:
            logger.error(f"Error extracting text from {filename}: {e}")
            text_content = ""
            
        return text_content

    def chunk_text(self, text: str, chunk_size: int = 1000, overlap: int = 100) -> list:
        """Simple recursive-like chunking based on paragraphs/lines."""
        if not text:
            return []
            
        chunks = []
        current_chunk = ""
        
        # Split by paragraphs first (rudimentary)
        paragraphs = text.split('\n')
        
        for para in paragraphs:
            para = para.strip()
            if not para: continue
            
            if len(current_chunk) + len(para) < chunk_size:
                current_chunk += para + "\n"
            else:
                if current_chunk:
                    chunks.append(current_chunk.strip())
                current_chunk = para + "\n"
                
                # Handle huge paragraphs
                while len(current_chunk) > chunk_size:
                    chunks.append(current_chunk[:chunk_size])
                    current_chunk = current_chunk[chunk_size - overlap:]
                    
        if current_chunk:
            chunks.append(current_chunk.strip())
            
        return chunks
