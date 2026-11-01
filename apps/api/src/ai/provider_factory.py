import logging
from apps.api.src.core.config import settings
from apps.api.src.ai.base_provider import BaseLLMProvider
from apps.api.src.ai.providers.mock_provider import MockLLMProvider
from apps.api.src.ai.providers.openai_provider import OpenAIProvider
from apps.api.src.ai.providers.gemini_provider import GeminiProvider

logger = logging.getLogger(__name__)


def get_ai_provider() -> BaseLLMProvider:
    """
    Factory returning the configured LLM provider instance.
    Falls back safely to MockLLMProvider if keys are not configured.
    """
    provider_name = (settings.AI_PROVIDER or "mock").lower()

    if provider_name == "openai":
        if settings.OPENAI_API_KEY:
            return OpenAIProvider(
                api_key=settings.OPENAI_API_KEY,
                model=settings.OPENAI_MODEL
            )
        logger.warning("OPENAI_API_KEY is not set. Falling back to MockLLMProvider.")
        return MockLLMProvider()

    if provider_name == "gemini":
        if settings.GEMINI_API_KEY:
            return GeminiProvider(
                api_key=settings.GEMINI_API_KEY,
                model=settings.GEMINI_MODEL
            )
        logger.warning("GEMINI_API_KEY is not set. Falling back to MockLLMProvider.")
        return MockLLMProvider()

    return MockLLMProvider()

