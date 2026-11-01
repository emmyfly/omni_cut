import pytest
from httpx import AsyncClient, ASGITransport
from apps.api.src.main import app
from apps.worker.src.media.transcription_service import TranscriptionService


# Evaluation dataset for Nigerian English, Nigerian Pidgin, and Local Expressions
AFRICAN_MARKET_EVALUATION_DATASET = [
    {
        "dialect": "Nigerian English",
        "audio_description": "Clear studio recording, Lagos corporate English accent",
        "prompt": "Abeg trim the first 5 seconds from the beginning.",
        "expected_action": "REMOVE_INTERVAL",
        "expected_params": {"cut_duration": 5.0}
    },
    {
        "dialect": "Nigerian Pidgin",
        "audio_description": "Colloquial street interview, informal Nigerian Pidgin",
        "prompt": "Make we cut out all the long pauses and dead air.",
        "expected_action": "REMOVE_SILENCE",
        "expected_params": {"preserve_natural_speech": True}
    },
    {
        "dialect": "Nigerian English & Social Media",
        "audio_description": "Content creator Nollywood teaser, vertical social edit",
        "prompt": "Create a short promotional edit for TikTok and Reels.",
        "expected_action": "CREATE_HIGHLIGHT",
        "expected_params": {"target_duration_sec": 30.0}
    },
    {
        "dialect": "Nigerian Pidgin / Multi-Speaker",
        "audio_description": "Podcast conversation between two Nigerian speakers",
        "prompt": "Generate captions and distinguish speakers who dey talk.",
        "expected_action": "ADD_CAPTION_TRACK",
        "expected_params": {"distinguish_speakers": True}
    },
    {
        "dialect": "Nigerian English Hook",
        "audio_description": "Vlog intro, seeking better audience engagement",
        "prompt": "Suggest a more engaging opening hook.",
        "expected_action": "REMOVE_INTERVAL",
        "expected_params": {"intro_trim": True}
    }
]


@pytest.mark.asyncio
async def test_african_market_nlp_prompt_evaluation():
    """
    Evaluates intent recognition accuracy on Nigerian English and Nigerian Pidgin
    video editing instructions.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create test project
        p_res = await client.post("/api/v1/projects", json={"title": "Naija NLP Eval", "aspect_ratio": "16:9"})
        assert p_res.status_code == 201
        project_id = p_res.json()["id"]

        successful_evals = 0
        total_evals = len(AFRICAN_MARKET_EVALUATION_DATASET)

        for item in AFRICAN_MARKET_EVALUATION_DATASET:
            res = await client.post("/api/v1/edits/generate-plan", json={
                "project_id": project_id,
                "user_prompt": item["prompt"]
            })
            assert res.status_code == 200
            plan = res.json()
            assert not plan["needs_clarification"], f"Failed to interpret: {item['prompt']}"

            actions = [a["action_type"] for a in plan["actions"]]
            assert item["expected_action"] in actions, (
                f"Dialect '{item['dialect']}': Expected action {item['expected_action']} in {actions}"
            )
            successful_evals += 1

        accuracy = (successful_evals / total_evals) * 100.0
        print(f"\nAfrican Market NLP Intent Recognition Accuracy: {accuracy:.1f}% ({successful_evals}/{total_evals})")
        assert accuracy == 100.0


def test_pidgin_vocabulary_and_transcription_coverage():
    """
    Verifies that Nigerian Pidgin vocabulary markers and supported African locales
    are registered in the transcription service.
    """
    locales = TranscriptionService.SUPPORTED_LOCALES
    assert "en-NG" in locales, "Nigerian English locale missing"
    assert "pcm-NG" in locales, "Nigerian Pidgin locale missing"

    # Verify calibration vocabulary coverage
    vocab = TranscriptionService.PIDGIN_VOCABULARY
    essential_pidgin_terms = ["dey", "wetin", "abeg", "wahala", "oga", "chop", "naija"]
    for term in essential_pidgin_terms:
        assert term in vocab, f"Essential Pidgin term '{term}' not found in vocabulary"


def test_noisy_audio_simulation_robustness():
    """
    Tests speech handling under noisy audio / low signal-to-noise ratio (SNR).
    Ensures graceful degradation and documented limitations notice.
    """
    noisy_words = [
        {"word": "[inaudible]", "start": 0.0, "end": 0.5, "speaker_id": "speaker_0", "speaker_name": "Speaker 1"},
        {"word": "Wetin", "start": 0.6, "end": 0.9, "speaker_id": "speaker_0", "speaker_name": "Speaker 1"},
        {"word": "dey", "start": 0.95, "end": 1.2, "speaker_id": "speaker_0", "speaker_name": "Speaker 1"},
        {"word": "happen", "start": 1.25, "end": 1.6, "speaker_id": "speaker_0", "speaker_name": "Speaker 1"}
    ]
    res = TranscriptionService._structure_transcript(
        words=noisy_words,
        language="pcm-NG",
        enable_diarization=True
    )
    assert res["language"] == "pcm-NG"
    assert "limitations_note" in res
    assert "Nigerian Pidgin" in res["limitations_note"]
    assert len(res["segments"]) >= 1

