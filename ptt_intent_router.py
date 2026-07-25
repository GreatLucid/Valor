
"""VALOR PTT INTENT ROUTER

Deterministic first-pass racing intent classifier for future PTT routing.
This module is intentionally SDK-free. main.py currently keeps the live routing
state, but this contract documents and supports the human-language tune.
"""
import re

class PTTIntentRouter:
    @staticmethod
    def normalize(text):
        return re.sub(r"\s+", " ", str(text or "").strip().lower())

    @classmethod
    def classify(cls, text):
        t = cls.normalize(text)
        if not t:
            return {"allowed": False, "intent": "empty", "confidence": 0.0}
        if any(p in t for p in ["where is he slow", "where is he slower", "where is he weak", "where is he weaker", "where am i faster", "where is he faster", "where is he quicker", "where do i defend", "where can i attack", "compare me to"]):
            return {"allowed": True, "domain": "racing", "intent": "OPPONENT_TURN_DELTA", "confidence": 0.9}
        if any(p in t for p in ["talk to me", "what do you see", "give me the picture", "what's the job", "how are we doing"]):
            return {"allowed": True, "domain": "racing", "intent": "DRIVING_SUMMARY", "confidence": 0.82}
        return {"allowed": True, "domain": "racing", "intent": "UNRESOLVED", "confidence": 0.5}
