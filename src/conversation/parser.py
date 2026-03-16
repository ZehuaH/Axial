"""
WhatsApp conversation parser - preprocesses messages for intent extraction.
"""
from dataclasses import dataclass
from datetime import datetime


@dataclass
class Message:
    direction: str  # "inbound" or "outbound"
    timestamp: datetime
    text: str
    index: int  # Position in conversation
    
    @property
    def is_inbound(self) -> bool:
        return self.direction == "inbound"
    
    @property
    def is_outbound(self) -> bool:
        return self.direction == "outbound"


@dataclass
class ParsedConversation:
    customer_id: str
    customer_name: str
    messages: list[Message]


class ConversationParser:
    """Parse and preprocess WhatsApp conversation JSON."""
    
    def parse(self, payload: dict) -> ParsedConversation:
        """
        Parse conversation payload into structured format.
        
        Args:
            payload: Raw JSON payload with customer_id, customer_name, conversation_history
        
        Returns:
            ParsedConversation with sorted, indexed messages
        """
        customer_id = payload.get("customer_id", "")
        customer_name = payload.get("customer_name", "")
        history = payload.get("conversation_history", [])
        
        messages = []
        for idx, msg in enumerate(history):
            timestamp = self._parse_timestamp(msg.get("timestamp", ""))
            messages.append(Message(
                direction=msg.get("direction", "inbound"),
                timestamp=timestamp,
                text=self._normalize_text(msg.get("text", "")),
                index=idx
            ))
        
        messages.sort(key=lambda m: m.timestamp)
        
        for i, msg in enumerate(messages):
            msg.index = i
        
        return ParsedConversation(
            customer_id=customer_id,
            customer_name=customer_name,
            messages=messages
        )
    
    def _parse_timestamp(self, ts_str: str) -> datetime:
        """Parse ISO format timestamp."""
        try:
            return datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            return datetime.now()
    
    def _normalize_text(self, text: str) -> str:
        """Normalize text: lowercase, strip whitespace."""
        return " ".join(text.lower().strip().split())
