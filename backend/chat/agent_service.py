import logging
import json
import re
from connectors.gemini_service import GeminiService
from connectors.sharepoint_service import SharePointService

logger = logging.getLogger(__name__)

class AgentService:
    def __init__(self, user):
        self.user = user
        self.sp_service = SharePointService(user=user)
        self.llm_service = GeminiService()
        self.max_steps = 10
        self.max_reads = 5

    def log_step(self, step, thought, action, observation, token_usage=None):
        """Helper to log step details consistently"""
        logger.info(f"Step {step}: THOUGHT: {thought}")
        logger.info(f"Step {step}: ACTION: {action}")
        if token_usage:
            logger.info(f"Step {step}: Token Usage - Prompt: {token_usage.get('prompt_tokens')}, Candidates: {token_usage.get('candidate_tokens')}, Total: {token_usage.get('total_tokens')}")
        logger.debug(f"Step {step}: OBSERVATION: {observation[:200]}..." if len(observation) > 200 else f"Step {step}: OBSERVATION: {observation}")


    def run_agent(self, query, history=[]):
        steps_log = []
        context_files_content = []
        read_count = 0
        
        # Construct specific system instructions for the Agent
        system_instruction = """
You are an intelligent agent capable of searching and reading files from SharePoint/OneDrive to answer user questions.
You act as a researcher who finds files, reads them, and synthesizes an answer.

TOOLS AVAILABLE:
1. SEARCH(query): Searches for files by name or content. Returns valid file metadata.
2. READ(file_id): Reads the content of a specific file.
3. ANSWER(text): Returns the final answer to the user.

RULES:
- You must output exactly in the format:
THOUGHT: [Your reasoning about what to do next]
ACTION: [One of the tools]

- Use SEARCH to find files. Using broad or multiple queries if needed.
- Use READ to get the content of the most promising files found in SEARCH.
- **CRITICAL**: Do NOT read more than 3 files unless absolutely necessary. Check file names and dates to pick the best ones.
- **IMPORTANT**: If SEARCH returns "No files found", do NOT explain why files might be missing.
- **GENERAL KNOWLEDGE**: If `SEARCH` finds no files, AND the user's question is about general knowledge (e.g., "Who is Obama?", "Capital of France?", "Situation in Venezuela"), you MAY answer from your own knowledge.
- **PRIVATE INFO**: If the question is about private data (e.g., "My budget", "Project Alpha") and `SEARCH` fails, you MUST say "I couldn't find any relevant files."
- **NOTE**: The `SEARCH` tool will AUTOMATICALLY read the content of the top 3 most relevant files and provide it in the observation. You do NOT need to call `READ` on them again. You only need to call `READ` if you want to inspect a file *not* in the top 3 auto-read list.
- When you have the answer, use ANSWER.

Example 1 (Normal Flow):
THOUGHT: User wants info about "budget". I will search for it.
ACTION: SEARCH("budget")
OBSERVATION: Found 5 files.
[Auto-Read] File: Budget_2024.xlsx
Content: ...
[Auto-Read] File: Q1_Finance.docx
Content: ...
THOUGHT: The auto-read content contains the budget details. I can answer now.
ACTION: ANSWER("The budget for 2024 includes...")

Example 2 (General Knowledge Fallback):
THOUGHT: User asks "Who is MS Dhoni?". I will search first to see if there are any bio files.
ACTION: SEARCH("MS Dhoni")
OBSERVATION: Found 0 files.
THOUGHT: No files found. But this is a general knowledge question. I can answer.
ACTION: ANSWER("Mahendra Singh Dhoni is a former Indian international cricketer...")

Example 3 (Private Query Fail):
THOUGHT: User asks "What is my bank balance?".
ACTION: SEARCH("bank balance")
OBSERVATION: Found 0 files.
THOUGHT: No files found. This is private info. I cannot answer.
ACTION: ANSWER("I could not find any files containing your bank balance.")
"""
        
        # Initial History setup
        current_history = []
        if history:
            for msg in history:
                role = "user" if msg.get("role") == "user" else "model"
                current_history.append({"role": role, "parts": [msg.get("content", "")]})
        
        # Let's start the messages list with system instruction
        # We need to prepend system instruction to the conversation or send it as the first message.
        # Since we are starting a NEW chat session with the model for this "Agent Run", 
        # but we want to respect previous context.
        # Best approach: Add system instruction to the *first* message we send in this loop, 
        # combined with the user's latest query.
        
        messages = [
            {"role": "user", "parts": [system_instruction + f"\n\nUser Question: {query}"]}
        ]
        
        final_answer = ""
        
        for step in range(self.max_steps):
            try:
                # 1. Call LLM
                # We need a proper chat session or just generate_content with history
                # Using the existing GeminiService helper might need adaptation or we just use raw model access?
                # The existing service is `generate_response(message, history, context_files)`
                # We can reuse it or instantiate a new chat.
                # Let's try reusing the service but we need to manage the "Turn" structure carefully.
                # Actually, standard GeminiService is for User<->Bot. 
                # Here we are User<->Agent(Model). 
                # We'll use the LLM service's internal model directly if possible or wrapped.
                
                # Let's assume we pass the WHOLE conversation so far as "history" to the `generate_response` method?
                # No, `generate_response` expects specific format.
                # Let's use `self.llm_service.model.start_chat` manually here for full control.
                
                chat = self.llm_service.model.start_chat(history=current_history)
                response = chat.send_message(messages[-1]["parts"][0] if step == 0 else messages[-1]["parts"][0])
                response_text = response.text
                
                # Extract Token Usage
                usage_metadata = response.usage_metadata
                prompt_tokens = usage_metadata.prompt_token_count
                candidate_tokens = usage_metadata.candidates_token_count
                total_tokens = usage_metadata.total_token_count
                
                step_usage = {
                    "prompt_tokens": prompt_tokens,
                    "candidate_tokens": candidate_tokens,
                    "total_tokens": total_tokens
                }
                
                logger.info(f"--- Step {step+1} Token Usage Coarse: {total_tokens} (P: {prompt_tokens}, C: {candidate_tokens}) ---")
                
                # 2. Parse Response
                # Expecting: THOUGHT: ... \n ACTION: ...
                thought_match = re.search(r"THOUGHT:(.*?)(?=ACTION:|$)", response_text, re.DOTALL)
                action_match = re.search(r"ACTION:(.*)", response_text, re.DOTALL)
                
                thought = thought_match.group(1).strip() if thought_match else "Thinking..."
                action_line = action_match.group(1).strip() if action_match else ""
                
                # Log step (Create entry object to update later)
                step_entry = {
                    "step": step + 1,
                    "thought": thought,
                    "action_raw": action_line,
                    "observation": "", # Will be populated after tool execution
                    "token_usage": step_usage
                }
                steps_log.append(step_entry)
                
                self.log_step(step+1, thought, action_line, "", step_usage)
                
                if not action_line:
                    # Model failed to output action, maybe it just answered?
                    # Fallback: treat whole text as answer if it doesn't look like a tool use
                    final_answer = response_text
                    break
                
                # 3. Execute Action
                tool_output = ""
                
                if action_line.startswith("ANSWER"):
                    # ANSWER("...")
                    match = re.search(r"ANSWER\((.*)\)", action_line, re.DOTALL)
                    if match:
                        final_answer = match.group(1).strip('"\'')
                    else:
                        final_answer = action_line.replace("ANSWER", "").strip()
                    break
                    
                elif action_line.startswith("SEARCH"):
                    # SEARCH("query")
                    # Flexible match: "query", 'query'
                    match = re.search(r"SEARCH\s*\(?[\"'](.*?)[\"']\)?", action_line, re.IGNORECASE)
                    if match:
                        search_q = match.group(1)
                        results = self.sp_service.search_files(search_q)
                        # Format results for the model
                        if not results:
                            tool_output = "Found 0 files."
                        else:
                            # Limit to top 20 metadata for listing
                            top_results = results[:20]
                            tool_output = f"Found {len(top_results)} files. Top 3 have been auto-read:\n"
                            
                            # 1. List findings (Brief)
                            for res in top_results[:5]: # Just show top 5 in list
                                tool_output += f"ID: {res['id']} | Name: {res['name']} | Created: {res['createdDateTime']}\n"
                            
                            # 2. Auto-Read Top 3
                            tool_output += "\n--- AUTO-READ CONTENT (Top 3) ---\n"
                            for i, res in enumerate(top_results[:3]):
                                try:
                                    # Reuse reading logic
                                    file_content = self.sp_service.get_file_content(file_id=res['id'])
                                    if file_content:
                                        # Use the extracted name directly
                                        text = self.sp_service.extract_text(res['name'], file_content)
                                        tool_output += f"\n[File {i+1}: {res['name']}]\nContent: {text[:4000]}...\n-------------------\n"
                                    else:
                                        tool_output += f"\n[File {i+1}: {res['name']}] - Failed to download.\n"
                                except Exception as e:
                                    logger.error(f"Auto-read failed for {res['name']}: {e}")
                                    tool_output += f"\n[File {i+1}: {res['name']}] - Error reading: {str(e)}\n"
                                    
                    else:
                        tool_output = "Invalid SEARCH format. Use SEARCH(\"query\")"
                        
                elif action_line.startswith("READ"):
                    # READ("id") or READ(id='...')
                    # Flexible match to catch: "id", 'id', id="id", id='id'
                    # We just want the value inside the quotes.
                    match = re.search(r"READ\s*\(?.*?(?:id\s*=\s*)?[\"'](.*?)[\"'].*?\)?", action_line, re.IGNORECASE)
                    if match:
                        file_identifier = match.group(1)
                        
                        # 1. Try reading as ID first
                        content = self.sp_service.get_file_content(file_id=file_identifier)
                        
                        # 2. If failed, it might be a FILENAME. Try searching for it.
                        if not content:
                            logger.info(f"READ failed for '{file_identifier}', assuming it might be a filename. Searching...")
                            search_results = self.sp_service.search_files(file_identifier)
                            if search_results and len(search_results) > 0:
                                found_id = search_results[0]['id']
                                found_name = search_results[0]['name']
                                logger.info(f"Resolved filename '{file_identifier}' to ID '{found_id}'. Retrying read.")
                                content = self.sp_service.get_file_content(file_id=found_id)
                                # Update identifier for extraction below
                                file_identifier = found_id 
                                logger.info(f"Successfully resolved and read file {found_name} ({found_id})") 
                                # (Optional: Update tool output to say "Resolved to...")
                            
                        if content:
                            # Use centralized extraction logic
                            try:
                                # Fetch metadata for name
                                meta_url = f"https://graph.microsoft.com/v1.0/me/drive/items/{file_identifier}"
                                import requests
                                meta_resp = requests.get(meta_url, headers=self.sp_service.get_headers())
                                if meta_resp.status_code == 200:
                                    filename = meta_resp.json().get('name')
                                else:
                                    # Fallback: if we resolved from search, use that name?
                                    # or just unknown
                                    filename = "unknown.txt"
                            except:
                                filename = "unknown.txt"
                                
                            text = self.sp_service.extract_text(filename, content)
                            tool_output = f"File Content ({filename}, truncated):\\n{text[:5000]}"
                            read_count += 1
                        else:
                            tool_output = f"Failed to download file content for '{file_identifier}'. If this is a filename, try SEARCH first."
                    else:
                        tool_output = "Invalid READ format. Use READ(\"file_id\")"
                
                else:
                    tool_output = "Unknown Tool. Available: SEARCH, READ, ANSWER."

                # Update observation in log
                # Update observation in log
                step_entry["observation"] = tool_output
                logger.info(f"Step {step+1} Result: {len(tool_output)} chars. Summary: {tool_output[:100].replace(chr(10), ' ')}...")

                # 4. Update History/Context for next turn
                # We need to feed the result back to the model
                next_prompt = f"OBSERVATION: {tool_output}"
                
                messages.append({"role": "model", "parts": [response_text]})
                messages.append({"role": "user", "parts": [next_prompt]})
                
            except Exception as e:
                logger.error(f"Agent Loop Error: {e}")
                steps_log.append({"step": step, "error": str(e)})
                final_answer = "I encountered an error while processing your request."
                break
                
        return final_answer, steps_log
