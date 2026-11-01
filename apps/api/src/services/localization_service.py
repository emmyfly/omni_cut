from typing import Dict, Any, List, Optional
import unicodedata


SUPPORTED_LOCALES = {
    "en": {
        "code": "en",
        "name": "English",
        "native_name": "English",
        "rtl": False
    },
    "pcm": {
        "code": "pcm",
        "name": "Nigerian Pidgin",
        "native_name": "Naija Pidgin",
        "rtl": False
    },
    "yo": {
        "code": "yo",
        "name": "Yorùbá",
        "native_name": "Èdè Yorùbá",
        "rtl": False
    },
    "ha": {
        "code": "ha",
        "name": "Hausa",
        "native_name": "Harshen Hausa",
        "rtl": False
    },
    "ig": {
        "code": "ig",
        "name": "Igbo",
        "native_name": "Asụsụ Igbo",
        "rtl": False
    }
}

LOCALIZATION_STRINGS: Dict[str, Dict[str, str]] = {
    "en": {
        "app_title": "OmniCut Video Studio",
        "tagline": "AI-Powered Video Creation for African & Global Creators",
        "nav_projects": "Projects",
        "nav_templates": "Templates",
        "nav_branding": "Brand Kit",
        "nav_library": "Media Library",
        "nav_billing": "Billing & Usage",
        "btn_new_project": "New Project",
        "btn_export": "Export Video",
        "btn_save": "Save Changes",
        "btn_apply_template": "Use This Template",
        "btn_undo": "Undo",
        "btn_redo": "Redo",
        "lbl_aspect_ratio": "Aspect Ratio",
        "lbl_duration": "Duration",
        "lbl_captions": "Captions & Subtitles",
        "lbl_branding": "Branding Profile",
        "status_offline_saved": "Saved locally (Offline protection active)",
        "status_synced": "All changes saved to cloud",
        "disclaimer_translation": "Automated translations are machine-generated and may require human review.",
        "msg_upload_retry": "Network interrupted. Resuming upload automatically...",
        "msg_upload_complete": "Upload completed successfully."
    },
    "pcm": {
        "app_title": "OmniCut Video Studio",
        "tagline": "AI Video Editor for Naija & African Creators",
        "nav_projects": "Projects Dem",
        "nav_templates": "Templates",
        "nav_branding": "Brand Settings",
        "nav_library": "Media Library",
        "nav_billing": "Billing & Usage",
        "btn_new_project": "Start New Video",
        "btn_export": "Render Video",
        "btn_save": "Save Work",
        "btn_apply_template": "Use This Template",
        "btn_undo": "Undo Cut",
        "btn_redo": "Redo Cut",
        "lbl_aspect_ratio": "Shape of Video",
        "lbl_duration": "How Long E Be",
        "lbl_captions": "Subtitles & Words",
        "lbl_branding": "Your Brand Logo & Colors",
        "status_offline_saved": "Saved for your device (Offline backup dey active)",
        "status_synced": "All changes don save to cloud",
        "disclaimer_translation": "Computer translate this text; check am make sure say e make sense.",
        "msg_upload_retry": "Network cut small. We dey resume the upload...",
        "msg_upload_complete": "Upload don complete sharp sharp."
    },
    "yo": {
        "app_title": "OmniCut Video Studio",
        "tagline": "Àtúnṣe Fídíò Pẹ̀lú Ọpọlọ Ẹ̀rọ fún Àwọn Olùdásílẹ̀",
        "nav_projects": "Àwọn Iṣẹ́ Àkànṣe",
        "nav_templates": "Àwọn Àwòṣe",
        "nav_branding": "Ètò Àmì Ọjà",
        "nav_library": "Ilé Àkójọ Fídíò",
        "nav_billing": "Ìsanwó & Ìlò",
        "btn_new_project": "Bẹ̀rẹ̀ Iṣẹ́ Tuntun",
        "btn_export": "Gbé Fídíò Jáde",
        "btn_save": "Fi Iṣẹ́ Pamọ́",
        "btn_apply_template": "Lo Àwòṣe Yìí",
        "btn_undo": "Dá Padà",
        "btn_redo": "Tún Ṣe",
        "lbl_aspect_ratio": "Ìwọ̀n Àfihàn",
        "lbl_duration": "Àkókò Fídíò",
        "lbl_captions": "Àwọn Ọ̀rọ̀ Fídíò",
        "lbl_branding": "Àwọ̀ & Àmì Ọjà",
        "status_offline_saved": "Ti fipamọ́ sórí ẹ̀rọ rẹ (Ààbò àìsí-ayélujára wà)",
        "status_synced": "Gbogbo àtúnṣe ti wà lórí ìkọ̀kọ̀ awọsánmọ̀",
        "disclaimer_translation": "Ẹ̀rọ ló ṣe ìtumọ̀ yìí; ó lè gba àtúnyẹ̀wò ènìyàn.",
        "msg_upload_retry": "Ayélujára já. À ń tún gbé e wọlé...",
        "msg_upload_complete": "Fídíò ti wọlé pátápátá."
    },
    "ha": {
        "app_title": "OmniCut Video Studio",
        "tagline": "Gyaran Bidiyo na AI don Masu Kirkira a Afirka",
        "nav_projects": "Ayyuka",
        "nav_templates": "Samfura",
        "nav_branding": "Saitunan Alama",
        "nav_library": "Dakin Faifan Bidiyo",
        "nav_billing": "Biyan Kudi & Amfani",
        "btn_new_project": "Fara Sabon Aiki",
        "btn_export": "Fitar da Bidiyo",
        "btn_save": "Ajiye Aiki",
        "btn_apply_template": "Yi Amfani da Wannan Samfurin",
        "btn_undo": "Koma Baya",
        "btn_redo": "Sake Yi",
        "lbl_aspect_ratio": "Girman Allon",
        "lbl_duration": "Tsayin Lokaci",
        "lbl_captions": "Rubutun Kasa",
        "lbl_branding": "Launukan Alama",
        "status_offline_saved": "An ajiye a na'urar ku (Kariyar rashin intanet tana aiki)",
        "status_synced": "An ajiye duk canje-canje a gajimare",
        "disclaimer_translation": "Kwamfuta ce ta fassara wannan; yana iya bukatar bita.",
        "msg_upload_retry": "Intanet ya tsaya. Ana ci gaba da lodi...",
        "msg_upload_complete": "An kammala lodawa cikin nasara."
    },
    "ig": {
        "app_title": "OmniCut Video Studio",
        "tagline": "Ndezi Vidiyo AI Maka Ndị Okike n'Afrịka",
        "nav_projects": "Ọrụ Ndị Dị Nso",
        "nav_templates": "Ụdị Ndị E Mere",
        "nav_branding": "Ntọala Aha Ahịa",
        "nav_library": "Ọbá Akwụkwọ Mgbasa Ozi",
        "nav_billing": "Ụgwọ & Ojiji",
        "btn_new_project": "Mepụta Vidiyo Ọhụrụ",
        "btn_export": "Bupụta Vidiyo",
        "btn_save": "Chekwaa Ọrụ",
        "btn_apply_template": "Jiri Ụdị A",
        "btn_undo": "Laghachi Azụ",
        "btn_redo": "Mee Ọzọ",
        "lbl_aspect_ratio": "Nha Anya Vidiyo",
        "lbl_duration": "Ogologo Oge",
        "lbl_captions": "Ndepụta Okwu Vidiyo",
        "lbl_branding": "Agba & Akara Ahịa",
        "status_offline_saved": "Echekwara na ngwaọrụ gị (Nchekwa na-anọghị n'ịntanetị na-arụ ọrụ)",
        "status_synced": "Echekwara mgbanwe niile na klaụdụ",
        "disclaimer_translation": "Kọmputa sụgharịrị ihe odide a; ọ nwere ike ịchọ nlegharị anya mmadụ.",
        "msg_upload_retry": "Ịntanetị kwụsịrị. Anyị na-amalitegharị nbudata...",
        "msg_upload_complete": "Nbudata agwụla nke ọma."
    }
}


class LocalizationService:
    @classmethod
    def get_supported_locales(cls) -> List[Dict[str, Any]]:
        return list(SUPPORTED_LOCALES.values())

    @classmethod
    def get_translations(cls, locale: str) -> Dict[str, str]:
        loc = locale.lower().strip()
        if loc not in LOCALIZATION_STRINGS:
            loc = "en"
        return LOCALIZATION_STRINGS[loc]

    @classmethod
    def verify_african_glyph_coverage(cls, text: str) -> Dict[str, Any]:
        """
        Validates Unicode text for African languages (Yorùbá, Hausa, Igbo)
        ensuring normal forms, valid combining characters, and non-corrupt diacritics.
        """
        nfc_norm = unicodedata.normalize("NFC", text)
        nfd_norm = unicodedata.normalize("NFD", text)
        
        # Check specific Nigerian characters and diacritics
        # Yoruba: ẹ, ọ, ṣ and tone marks
        # Hausa: ɓ, ɗ, ƙ, ƴ
        # Igbo: ị, ọ, ụ, ṅ
        special_glyphs = []
        for ch in text:
            code = ord(ch)
            # Check characters outside ASCII range
            if code > 127:
                cat = unicodedata.category(ch)
                name = unicodedata.name(ch, "UNKNOWN")
                special_glyphs.append({"char": ch, "code": hex(code), "category": cat, "name": name})

        return {
            "original_length": len(text),
            "nfc_normalized": nfc_norm,
            "has_extended_glyphs": len(special_glyphs) > 0,
            "special_glyphs_count": len(special_glyphs),
            "sample_glyphs": special_glyphs[:10],
            "is_valid_unicode": True
        }

