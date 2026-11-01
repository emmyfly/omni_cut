from abc import ABC, abstractmethod
from typing import Dict, Any, List


class BaseLLMProvider(ABC):
    """
    Abstract interface for AI providers powering OmniCut's natural-language
    video editing orchestration.
    """

    @abstractmethod
    async def generate_edit_plan(
        self,
        user_prompt: str,
        timeline_data: Dict[str, Any],
        assets: List[Dict[str, Any]],
        project_context: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Analyze user intent against the current project timeline and media metadata,
        and generate a structured editing plan matching the ProposedEditPlan schema.
        """
        pass

