from typing import Any, Optional, Protocol

from app.persona.engine import PersonaManager


class SupportsGenerateResponse(Protocol):
    def generate_response(
        self,
        prompt: str,
        system_context: Optional[str] = None,
    ) -> Any:
        ...


class PersonaIntegratedResponder:
    """
    Small adapter that injects persona instructions into every LLM response.
    """

    def __init__(
        self,
        llm_client: SupportsGenerateResponse,
        username: str = "default",
    ) -> None:
        self.llm = llm_client
        self.persona_manager = PersonaManager(username=username)

    def generate_response(self, user_query: str) -> Any:
        system_instruction = self.persona_manager.get_system_instruction()
        return self.llm.generate_response(
            prompt=user_query,
            system_context=system_instruction,
        )


def generate_response_with_persona(
    llm_client: SupportsGenerateResponse,
    user_query: str,
    persona_manager: Optional[PersonaManager] = None,
) -> Any:
    """
    Functional helper for projects that do not want a wrapper class.
    """

    manager = persona_manager or PersonaManager()
    system_instruction = manager.get_system_instruction()
    return llm_client.generate_response(
        prompt=user_query,
        system_context=system_instruction,
    )
