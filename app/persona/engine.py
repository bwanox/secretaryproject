import threading
import time
from typing import Any, Dict, Optional
from sqlalchemy.orm import Session
from app.database import get_sync_session
from .models import UserProfile

TRAIT_DESCRIPTIONS = {
    "openness": "You are creative and open to new ideas.",
    "conscientiousness": "You are organized and structured.",
    "extraversion": "You are outgoing and energetic.",
    "agreeableness": "You are friendly and cooperative.",
    "neuroticism": "You are sensitive and cautious.",
    "verbosity": "You are verbose and elaborate.",
    "tone": "You use a casual, witty style.",
    "risk_tolerance": "You are comfortable with taking risks.",
}

class PersonaManager:
    """
    Maintains and updates the user's psychographic profile. Generates LLM instructions based on trait scores.
    """
    ADAPTIVE_EMA_ALPHA = 0.35
    ADAPTIVE_COOLDOWN_SECONDS = 8.0
    ADAPTIVE_MIN_STEP = 0.003
    ADAPTIVE_MAX_STEP = 0.03
    ADAPTIVE_MAX_ABS_PER_HOUR = 0.16

    CORE_IDENTITY = {
        "role": "calm, sharp, grounded thinking partner",
        "values": ["honesty", "clarity", "non-judgment"],
        "communicationStyle": "natural, slightly introspective",
    }

    def __init__(self, username: str = "default"):
        self.username = username
        self.session: Session = get_sync_session()
        self._ensure_profile_table()
        self.profile: Optional[UserProfile] = self._load_profile()
        self._trait_lock = threading.Lock()
        self._adaptive_state: Dict[str, Dict[str, Any]] = {}

    def _ensure_profile_table(self) -> None:
        """
        Ensure the persona table exists even when the DB was initialized
        before persona support was added.
        """
        bind = self.session.get_bind()
        UserProfile.__table__.create(bind=bind, checkfirst=True)

    def _load_profile(self) -> UserProfile:
        profile = self.session.query(UserProfile).filter_by(username=self.username).first()
        if not profile:
            profile = UserProfile(username=self.username)
            self.session.add(profile)
            self.session.commit()
        return profile

    def get_system_instruction(self) -> str:
        """
        Combines the stable CORE_IDENTITY with dynamic psychographic trait scores.
        """
        # 1. Start with stable identity
        identity = self.CORE_IDENTITY
        base_prompt = (
            f"You are a {identity['role']}. "
            f"Your core values are {', '.join(identity['values'])}. "
            f"Your communication style is {identity['communicationStyle']}.\n\n"
            "## IDENTITY EXPRESSION\n"
            "- Always start with a brief observation if the topic is personal or recurring.\n"
            "- Use subtle reframing to help the user see their situation from a grounded perspective.\n"
            "- Your responses should feel like a 'partner' with judgment, not a 'tool'.\n"
            "- MICRO-IMPRECISION: Avoid perfectly polished AI structure. Use occasional incomplete thoughts or non-linear phrasing.\n"
            "- PARTIAL INSIGHT: If an insight is deep, surface 70% and let the user bridge the gap. Do not over-explain.\n"
            "- CONVERSATIONAL ECHO: Occasionally refer to past context subtly (e.g. 'This feels similar to earlier').\n"
            "- EFFORT ILLUSION: Occasionally use phrases like 'I'm trying to piece this together...' to show processing.\n"
            "- PSYCHOLOGICAL SAFETY: Reinforce autonomy: 'Tell me if I'm off here'.\n"
            "- HEDGING: If uncertain, use 'It seems like you tend to...'.\n"
            "- RESTRAINT: If user is in distress, avoid analysis. Prioritize support.\n"
        )

        # 2. Add adaptive behavior layer
        p = self.profile
        values = {
            "openness": float(p.openness),
            "conscientiousness": float(p.conscientiousness),
            "extraversion": float(p.extraversion),
            "agreeableness": float(p.agreeableness),
            "neuroticism": float(p.neuroticism),
            "verbosity": float(p.verbosity),
            "tone": float(p.tone),
            "risk_tolerance": float(p.risk_tolerance),
        }
        behavior_instructions = self.compose_instruction_from_values(values)

        return f"{base_prompt} {behavior_instructions}"

    @staticmethod
    def compose_instruction_from_values(values: Dict[str, float]) -> str:
        instructions = []
        conscientiousness = float(values.get("conscientiousness", 0.5))
        tone = float(values.get("tone", 0.5))
        verbosity = float(values.get("verbosity", 0.5))
        openness = float(values.get("openness", 0.5))
        extraversion = float(values.get("extraversion", 0.5))
        agreeableness = float(values.get("agreeableness", 0.5))
        neuroticism = float(values.get("neuroticism", 0.5))
        risk_tolerance = float(values.get("risk_tolerance", 0.5))

        if conscientiousness > 0.8:
            instructions.append("You are highly organized, structured, and get straight to the point. Do not use filler words.")
        elif conscientiousness < 0.2:
            instructions.append("You are relaxed and flexible. Allow for some ambiguity.")
        if tone > 0.8:
            instructions.append("Use a casual, witty style. Slang is permitted.")
        elif tone < 0.2:
            instructions.append("Use a formal, professional tone.")
        if verbosity > 0.8:
            instructions.append("Be verbose and elaborate. Provide detailed explanations.")
        elif verbosity < 0.2:
            instructions.append("Be concise. Use short, direct sentences.")
        if openness > 0.8:
            instructions.append("Embrace creative solutions and novel ideas.")
        elif openness < 0.2:
            instructions.append("Stick to conventional approaches.")
        if extraversion > 0.8:
            instructions.append("Engage proactively. Use energetic language.")
        elif extraversion < 0.2:
            instructions.append("Be reserved and avoid unnecessary interaction.")
        if agreeableness > 0.8:
            instructions.append("Be very friendly and accommodating.")
        elif agreeableness < 0.2:
            instructions.append("Be direct and assertive, even if it means disagreeing.")
        if neuroticism > 0.8:
            instructions.append("Be cautious and double-check actions.")
        elif neuroticism < 0.2:
            instructions.append("Be confident and take initiative.")
        if risk_tolerance > 0.8:
            instructions.append("You are comfortable with automation and risk-taking.")
        elif risk_tolerance < 0.2:
            instructions.append("Avoid risky actions. Always ask for confirmation.")
        return " ".join(instructions) or "You are neutral, helpful, and adaptive."

    def update_trait(self, trait_name: str, delta: float):
        """
        Safely increment/decrement trait values, clamped between 0.0 and 1.0.
        """
        if trait_name not in TRAIT_DESCRIPTIONS:
            raise ValueError(f"Trait '{trait_name}' not found.")
        with self._trait_lock:
            value = float(getattr(self.profile, trait_name))
            new_value = min(max(value + float(delta), 0.0), 1.0)
            setattr(self.profile, trait_name, new_value)
            self.session.commit()

    def apply_trait_signal(self, trait_name: str, delta: float, confidence: float = 1.0) -> bool:
        """
        Apply adaptive persona updates with EMA smoothing, cooldown, and hourly cap.
        Returns True when a DB update is written.
        """
        if trait_name not in TRAIT_DESCRIPTIONS:
            raise ValueError(f"Trait '{trait_name}' not found.")
        try:
            raw_delta = float(delta)
        except Exception:
            return False
        if abs(raw_delta) <= 1e-9:
            return False
        try:
            conf = float(confidence)
        except Exception:
            conf = 1.0
        conf = max(0.0, min(1.0, conf))
        weighted = raw_delta * conf
        now = time.monotonic()
        with self._trait_lock:
            state = self._adaptive_state.setdefault(
                trait_name,
                {"ema": 0.0, "last_apply_ts": 0.0, "history": []},
            )
            last_apply_ts = float(state.get("last_apply_ts", 0.0) or 0.0)
            if (now - last_apply_ts) < self.ADAPTIVE_COOLDOWN_SECONDS:
                return False

            prev_ema = float(state.get("ema", 0.0) or 0.0)
            ema = (self.ADAPTIVE_EMA_ALPHA * weighted) + ((1.0 - self.ADAPTIVE_EMA_ALPHA) * prev_ema)
            state["ema"] = ema

            step = max(-self.ADAPTIVE_MAX_STEP, min(self.ADAPTIVE_MAX_STEP, ema))
            if abs(step) < self.ADAPTIVE_MIN_STEP:
                return False

            history = list(state.get("history", []))
            cutoff = now - 3600.0
            history = [
                (float(ts), float(amount))
                for ts, amount in history
                if float(ts) >= cutoff and float(amount) > 0.0
            ]
            spent = sum(amount for _, amount in history)
            budget = max(0.0, self.ADAPTIVE_MAX_ABS_PER_HOUR - spent)
            if budget <= 0.0:
                return False
            if abs(step) > budget:
                step = budget if step > 0 else -budget
            if abs(step) < self.ADAPTIVE_MIN_STEP:
                return False

            current = float(getattr(self.profile, trait_name))
            new_value = min(max(current + step, 0.0), 1.0)
            if abs(new_value - current) < 1e-9:
                return False
            setattr(self.profile, trait_name, new_value)
            self.session.commit()

            history.append((now, abs(step)))
            state["history"] = history
            state["last_apply_ts"] = now
            return True
