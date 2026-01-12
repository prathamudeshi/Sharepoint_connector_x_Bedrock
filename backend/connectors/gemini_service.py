import google.generativeai as genai
import os
from dotenv import load_dotenv
from typing import List, Dict, Any
from .llm_interface import LLMInterface
import logging

logger = logging.getLogger('connectors')

load_dotenv()

class GeminiService(LLMInterface):
    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY not found in environment variables")
        
        genai.configure(api_key=api_key)
        # User explicitly requested gemini-3-flash-preview
        self.model_name = "gemini-3-flash-preview"
        try:
             self.model = genai.GenerativeModel(self.model_name)
        except Exception as e:
             # Fallback or log error if the model name is invalid in the SDK
             print(f"Warning: Could not load {self.model_name}, falling back to gemini-3-flash-preview. Error: {e}")
             self.model = genai.GenerativeModel("gemini-3-flash-preview")


    def generate_response(self, message: str, history: List[Dict[str, str]] = None, context_files: List[Any] = None) -> str:
        # Construct chat history for Gemini
        chat_history = []
        if history:
            for msg in history:
                role = "user" if msg.get("role") == "user" else "model"
                chat_history.append({"role": role, "parts": [msg.get("content", "")]})
        
        # Start chat session
        chat = self.model.start_chat(history=chat_history)
        
        # Prepare message payload
        user_parts = []
        
        # Add context files as parts
        if context_files:
            for item in context_files:
                if isinstance(item, str):
                    # Legacy text content
                    user_parts.append(item)
                elif isinstance(item, dict) and "data" in item and "mime_type" in item:
                    # Native file content
                    user_parts.append({
                        "mime_type": item["mime_type"],
                        "data": item["data"]
                    })
        
        # Add text message
        user_parts.append(message)

        response = chat.send_message(user_parts)
        
        try:
            if hasattr(response, 'usage_metadata'):
                usage = response.usage_metadata
                logger.info(f"Token Usage | Operation: Chat | Model: {self.model_name} | Input: {usage.prompt_token_count} | Output: {usage.candidates_token_count} | Total: {usage.total_token_count}")
        except Exception:
            pass

        return response.text

    def stream_response(self, message: str, history: List[Dict[str, str]] = None, context_files: List[str] = None):
        chat_history = []
        if history:
            for msg in history:
                role = "user" if msg.get("role") == "user" else "model"
                chat_history.append({"role": role, "parts": [msg.get("content", "")]})
        
        chat = self.model.start_chat(history=chat_history)
        
        prompt = message
        if context_files:
            context_str = "\n\n".join([f"--- File Content ---\n{c}" for c in context_files])
            prompt = f"{context_str}\n\nQuestion: {message}"

        response = chat.send_message(prompt, stream=True)
        for chunk in response:
            if chunk.text:
                yield chunk.text

    def embed_text(self, text: str) -> List[float]:
        """Generates embedding for the given text using text-embedding-004."""
        try:
             result = genai.embed_content(
                model="models/text-embedding-004",
                content=text,
                task_type="retrieval_document",
                title="Embedding of single chunk"
             )
             # Embedding API doesn't always return token counts, log char length as proxy
             logger.info(f"Token Usage | Operation: Embedding | Model: text-embedding-004 | Input Chars: {len(text)}")
             return result['embedding']
        except Exception as e:
             print(f"Error generating embedding: {e}")
             return []

    def extract_intent(self, query: str) -> Dict[str, Any]:
        """
        Analyzes the user query to determine intent and extract metadata filters.
        Returns JSON structure.
        """
        prompt = f"""
        You are an intelligent search assistant for a corporate SharePoint system.
        Analyze the following user query and extract the intent and filters.
        
        Query: "{query}"
        
        Return pure JSON with this structure:
        {{
            "intent": "search" | "report" | "summarize" | "compare" | "chat",
            "filters": {{
                "year": int | null,
                "quarter": "Q1"|"Q2"|"Q3"|"Q4" | null,
                "department": string | null,
                "file_type": string | null
            }},
            "search_query": "optimized keyword search query"
        }}
        """
        
        try:
             model = genai.GenerativeModel('gemini-3-flash-preview', generation_config={"response_mime_type": "application/json"})
             response = model.generate_content(prompt)
             
             try:
                if hasattr(response, 'usage_metadata'):
                    usage = response.usage_metadata
                    logger.info(f"Token Usage | Operation: IntentExtraction | Model: {self.model_name} | Input: {usage.prompt_token_count} | Output: {usage.candidates_token_count} | Total: {usage.total_token_count}")
             except Exception:
                pass
                
             import json
             return json.loads(response.text)
        except Exception as e:
             print(f"Error extraction intent: {e}")
             # Fallback
             return {"intent": "search", "filters": {}, "search_query": query}

    def describe_image(self, image_data: bytes, mime_type: str) -> str:
        """
        Generates a description/transcription of an image using Gemini Vision.
        """
        try:
             model = genai.GenerativeModel('gemini-3-flash-preview')
             
             prompt = "Analyze this image. If it contains text, transcribe it exactly. If it is a photo, describe it in detail. Return a combined text representation."
             
             response = model.generate_content([
                 prompt,
                 {"mime_type": mime_type, "data": image_data}
             ])
             
             try:
                if hasattr(response, 'usage_metadata'):
                    usage = response.usage_metadata
                    logger.info(f"Token Usage | Operation: Vision | Model: {self.model_name} | Input: {usage.prompt_token_count} | Output: {usage.candidates_token_count} | Total: {usage.total_token_count}")
             except Exception:
                pass
             
             return response.text
        except Exception as e:
             print(f"Error describing image: {e}")
             return ""
