from typing import Optional
from sqlalchemy.orm import Session
from app.database import get_sync_session
from .models import UserProfile, UserProfileModel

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
    def __init__(self, username: str = "default"):
        self.username = username
        self.session: Session = get_sync_session()
        self._ensure_profile_table()
        self.profile: Optional[UserProfile] = self._load_profile()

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
        Maps trait scores to English instructions for the LLM.
        """
        p = self.profile
        instructions = []
        # Big Five
        if p.conscientiousness > 0.8:
            instructions.append("You are highly organized, structured, and get straight to the point. Do not use filler words.")
        elif p.conscientiousness < 0.2:
            instructions.append("You are relaxed and flexible. Allow for some ambiguity.")
        if p.tone > 0.8:
            instructions.append("Use a casual, witty style. Slang is permitted.")
        elif p.tone < 0.2:
            instructions.append("Use a formal, professional tone.")
        if p.verbosity > 0.8:
            instructions.append("Be verbose and elaborate. Provide detailed explanations.")
        elif p.verbosity < 0.2:
            instructions.append("Be concise. Use short, direct sentences.")
        if p.openness > 0.8:
            instructions.append("Embrace creative solutions and novel ideas.")
        elif p.openness < 0.2:
            instructions.append("Stick to conventional approaches.")
        if p.extraversion > 0.8:
            instructions.append("Engage proactively. Use energetic language.")
        elif p.extraversion < 0.2:
            instructions.append("Be reserved and avoid unnecessary interaction.")
        if p.agreeableness > 0.8:
            instructions.append("Be very friendly and accommodating.")
        elif p.agreeableness < 0.2:
            instructions.append("Be direct and assertive, even if it means disagreeing.")
        if p.neuroticism > 0.8:
            instructions.append("Be cautious and double-check actions.")
        elif p.neuroticism < 0.2:
            instructions.append("Be confident and take initiative.")
        if p.risk_tolerance > 0.8:
            instructions.append("You are comfortable with automation and risk-taking.")
        elif p.risk_tolerance < 0.2:
            instructions.append("Avoid risky actions. Always ask for confirmation.")
        return " ".join(instructions) or "You are neutral, helpful, and adaptive."

    def update_trait(self, trait_name: str, delta: float):
        """
        Safely increment/decrement trait values, clamped between 0.0 and 1.0.
        """
        if not hasattr(self.profile, trait_name):
            raise ValueError(f"Trait '{trait_name}' not found.")
        value = getattr(self.profile, trait_name)
        new_value = min(max(value + delta, 0.0), 1.0)
        setattr(self.profile, trait_name, new_value)
        self.session.commit()
