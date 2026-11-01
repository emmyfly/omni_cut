from typing import List, Dict, Any
from fastapi import APIRouter
from pydantic import BaseModel
from apps.api.src.services.localization_service import (
    LocalizationService, SUPPORTED_LOCALES, LOCALIZATION_STRINGS
)

router = APIRouter(prefix="/localization", tags=["Localization & African Languages"])


class GlyphValidationRequest(BaseModel):
    text: str


@router.get("/locales", response_model=List[Dict[str, Any]])
async def list_supported_locales():
    """
    Returns available user interface locales, including Nigerian Pidgin, Yorùbá, Hausa, and Igbo.
    """
    return LocalizationService.get_supported_locales()


@router.get("/translations/{locale}")
async def get_locale_translations(locale: str):
    """
    Returns key-value UI translations for the requested locale with fallback to English.
    """
    return {
        "locale": locale,
        "strings": LocalizationService.get_translations(locale)
    }


@router.post("/validate-glyphs")
async def validate_african_glyphs(payload: GlyphValidationRequest):
    """
    Validates Unicode character coverage, diacritics, and combining marks for African languages.
    """
    return LocalizationService.verify_african_glyph_coverage(payload.text)

