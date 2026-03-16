"""
LLM Session Manager - Initialize once with system prompt, reuse for multiple queries.
Reduces token usage by avoiding repeated system prompt transmission.
"""
import json
import re
from dataclasses import dataclass
from typing import Any

from ..catalog.data import CATALOG, CATALOG_LLM_SYSTEM


@dataclass
class LLMSession:
    """
    Manages a persistent LLM session with pre-loaded system context.
    
    Benefits:
    - System prompt sent only once during initialization
    - Subsequent queries only send user messages (~20-50 tokens each)
    - Chat history maintained for context continuity
    """
    
    provider: str
    model: str
    api_key: str
    _client: Any = None
    _chat_session: Any = None
    _initialized: bool = False
    
    def initialize(self) -> bool:
        """
        Initialize the LLM session with system prompt.
        Returns True if successful.
        """
        if self._initialized:
            return True
        
        try:
            if self.provider == "gemini":
                self._init_gemini()
            elif self.provider == "openai":
                self._init_openai()
            elif self.provider == "anthropic":
                self._init_anthropic()
            else:
                raise ValueError(f"Unsupported provider: {self.provider}")
            
            self._initialized = True
            print(f"[LLM Session] Initialized with {self.provider}/{self.model}")
            print(f"[LLM Session] System prompt loaded ({len(CATALOG_LLM_SYSTEM)} chars)")
            return True
            
        except Exception as e:
            print(f"[LLM Session] Initialization failed: {e}")
            return False
    
    def _init_gemini(self):
        """Initialize Gemini client."""
        from google import genai
        
        self._client = genai.Client(api_key=self.api_key)
        # Store config for use in queries (no chat session, direct calls are more reliable)
        self._chat_session = {"system": CATALOG_LLM_SYSTEM, "history": []}
    
    def _init_openai(self):
        """Initialize OpenAI client with system message."""
        from openai import OpenAI
        
        self._client = OpenAI(api_key=self.api_key)
        # OpenAI doesn't have persistent sessions, but we'll manage message history
        self._chat_session = {
            "messages": [
                {"role": "system", "content": CATALOG_LLM_SYSTEM}
            ]
        }
    
    def _init_anthropic(self):
        """Initialize Anthropic client with system prompt."""
        import anthropic
        
        self._client = anthropic.Anthropic(api_key=self.api_key)
        self._chat_session = {
            "system": CATALOG_LLM_SYSTEM,
            "messages": []
        }
    
    def query(self, user_message: str, log_sink: list | None = None) -> dict | None:
        """
        Send a query to the LLM session.
        Only the user message is sent (system prompt already loaded).

        Args:
            user_message: The user's query (e.g., "Customer: necesito banner exterior")
            log_sink: If provided, append LLM log lines (e.g. tokens)
        """
        if not self._initialized:
            if not self.initialize():
                return None
        try:
            if self.provider == "gemini":
                return self._query_gemini(user_message, log_sink=log_sink)
            elif self.provider == "openai":
                return self._query_openai(user_message, log_sink=log_sink)
            elif self.provider == "anthropic":
                return self._query_anthropic(user_message, log_sink=log_sink)
        except Exception as e:
            if log_sink:
                log_sink.append(f"LLM query failed: {e}")
            return None

    def _append_usage(self, log_sink: list | None, kind: str, response: Any) -> None:
        """Append usage/token info to log_sink when available (for debug)."""
        if not log_sink:
            return
        usage = getattr(response, "usage_metadata", None) or getattr(
            response, "usage", None
        )
        inp = out = None
        if usage:
            inp = getattr(usage, "prompt_token_count", None) or getattr(
                usage, "input_tokens", None
            )
            out = getattr(usage, "candidates_token_count", None) or getattr(
                usage, "output_tokens", None
            )
        log_sink.append(f"LLM called ({kind})")
        log_sink.append(f"  input_tokens={inp}, output_tokens={out}")

    def _query_gemini(self, user_message: str, log_sink: list | None = None) -> dict | None:
        """Query Gemini using direct generate_content."""
        from google.genai import types

        full_prompt = f"{self._chat_session['system']}\n\n{user_message}"
        try:
            response = self._client.models.generate_content(
                model=self.model,
                contents=full_prompt,
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    max_output_tokens=500,
                    response_mime_type="application/json",
                )
            )
            self._append_usage(log_sink, "full_analysis", response)
            content = response.text
            if not content and response.candidates:
                candidate = response.candidates[0]
                if candidate.content and candidate.content.parts:
                    content = "".join(
                        p.text for p in candidate.content.parts
                        if hasattr(p, "text") and p.text
                    )
            if log_sink and content:
                log_sink.append(f"  LLM raw response ({len(content)} chars): {content[:800]!r}")
            parsed = self._parse_json(content)
            if log_sink:
                if parsed is None:
                    log_sink.append("  LLM parse: failed (returned None)")
                else:
                    raw_items = parsed.get("items", []) or parsed.get("line_items", [])
                    log_sink.append(f"  LLM parse: keys={list(parsed.keys())}, items_count={len(raw_items)}")
                    if raw_items:
                        log_sink.append(f"  LLM first item: {raw_items[0]!r}")
            return parsed
        except Exception as e:
            if log_sink:
                log_sink.append(f"  LLM query error: {e}")
            return None
    
    def _query_openai(self, user_message: str, log_sink: list | None = None) -> dict | None:
        """Query OpenAI with message history."""
        self._chat_session["messages"].append({"role": "user", "content": user_message})
        response = self._client.chat.completions.create(
            model=self.model,
            messages=self._chat_session["messages"],
            temperature=0.1,
            max_tokens=300,
            response_format={"type": "json_object"}
        )
        self._append_usage(log_sink, "full_analysis", response)
        content = response.choices[0].message.content
        self._chat_session["messages"].append({"role": "assistant", "content": content})
        return self._parse_json(content)

    def _query_anthropic(self, user_message: str, log_sink: list | None = None) -> dict | None:
        """Query Anthropic with message history."""
        self._chat_session["messages"].append({"role": "user", "content": user_message})
        response = self._client.messages.create(
            model=self.model,
            system=self._chat_session["system"],
            max_tokens=300,
            messages=self._chat_session["messages"]
        )
        self._append_usage(log_sink, "full_analysis", response)
        content = response.content[0].text
        self._chat_session["messages"].append({"role": "assistant", "content": content})
        return self._parse_json(content)
    
    def _parse_json(self, content: str) -> dict | None:
        """Parse JSON from LLM response, handling markdown code blocks."""
        if not content:
            return None
        
        # Remove markdown code blocks if present
        # Handle ```json ... ``` or ``` ... ```
        cleaned = content.strip()
        if "```" in cleaned:
            # Extract content between code blocks
            code_match = re.search(r'```(?:json)?\s*([\s\S]*?)```', cleaned)
            if code_match:
                cleaned = code_match.group(1).strip()
        
        # Try to parse the cleaned content
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            # Last resort: extract JSON object from anywhere in the text
            json_match = re.search(r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}', cleaned, re.DOTALL)
            if json_match:
                try:
                    return json.loads(json_match.group())
                except json.JSONDecodeError:
                    pass
            return None
    
    def reset(self):
        """Reset the session (clear chat history)."""
        self._initialized = False
        self._chat_session = None
        print("[LLM Session] Session reset")


# Global session instance (singleton pattern)
_session_instance: LLMSession | None = None


def get_llm_session(provider: str = "gemini", model: str = None, api_key: str = None) -> LLMSession:
    """
    Get or create the global LLM session.
    
    Usage:
        session = get_llm_session()
        session.initialize()  # Called once
        result = session.query("Customer: necesito banner")  # Called many times
    """
    global _session_instance
    
    import os
    
    if api_key is None:
        if provider == "gemini":
            api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        elif provider == "openai":
            api_key = os.getenv("OPENAI_API_KEY")
        elif provider == "anthropic":
            api_key = os.getenv("ANTHROPIC_API_KEY")
    
    if model is None:
        if provider == "gemini":
            model = "gemini-2.5-flash"
        elif provider == "openai":
            model = "gpt-4o-mini"
        elif provider == "anthropic":
            model = "claude-3-haiku-20240307"
    
    if _session_instance is None or _session_instance.provider != provider:
        _session_instance = LLMSession(
            provider=provider,
            model=model,
            api_key=api_key
        )
    
    return _session_instance
