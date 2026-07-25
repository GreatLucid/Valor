
"""VALOR RADIO DIRECTOR

Small arbitration contract for the next radio-feel pass. It is deliberately
side-effect-free: callers provide a packet, Director returns the same packet with
recommendations. This lets main.py keep ownership of audio, event timing, and UI.
"""
import time

class RadioDirector:
    SAFETY_LANES = {"flag", "spotter", "critical"}

    @classmethod
    def prepare_call(cls, packet, *, now=None):
        now = float(now or time.time())
        p = dict(packet or {})
        lane = str(p.get("lane") or p.get("category") or "info").lower()
        p.setdefault("requested_at", now)
        p.setdefault("lane", lane)
        if lane in {"ptt"}:
            p.setdefault("interrupt_current", True)
            p.setdefault("flush", True)
            p.setdefault("max_age_sec", 30.0)
        elif lane == "coaching":
            p.setdefault("guaranteed_when_enabled", True)
            p.setdefault("max_age_sec", 20.0)
        elif lane == "racecraft":
            p.setdefault("can_delay", True)
            p.setdefault("must_revalidate", True)
            p.setdefault("max_age_sec", 8.0)
        elif lane in cls.SAFETY_LANES:
            p.setdefault("interrupt_current", True)
            p.setdefault("max_age_sec", 3.5)
        else:
            p.setdefault("can_delay", True)
            p.setdefault("max_age_sec", 6.0)
        return p
