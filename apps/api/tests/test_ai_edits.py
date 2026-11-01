import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from apps.api.src.main import app
from apps.api.src.db.base import Base
from apps.api.src.db.session import get_db
from apps.api.src.core.config import settings
from apps.api.src.ai.providers.mock_provider import MockLLMProvider
from apps.api.src.ai.compiler import EditPlanCompiler
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, Clip, CanvasConfig, AspectRatio, TrackType,
    EditAction, EditActionType, ProposedEditPlan
)

# Force local storage and mock AI provider
settings.USE_LOCAL_STORAGE_FALLBACK = True
settings.AI_PROVIDER = "mock"


@pytest.mark.asyncio
async def test_mock_ai_provider_keyword_mapping():
    provider = MockLLMProvider()
    timeline_mock = {
        "duration_seconds": 45.0,
        "canvas": {"width": 1920, "height": 1080, "aspect_ratio": "16:9"},
        "tracks": []
    }
    project_mock = {"project_id": "proj_123", "title": "Test Reel"}

    # Prompt requesting silence removal, 9:16 vertical crop, and captions
    plan = await provider.generate_edit_plan(
        user_prompt="Cut out all silences, reframe for tiktok 9:16, add subtitles and boost audio",
        timeline_data=timeline_mock,
        assets=[],
        project_context=project_mock
    )

    action_types = [a["action_type"] for a in plan["actions"]]
    assert "REMOVE_SILENCE" in action_types
    assert "APPLY_ASPECT_RATIO" in action_types
    assert "ADD_CAPTION_TRACK" in action_types
    assert "ENHANCE_AUDIO" in action_types
    assert plan["project_id"] == "proj_123"


def test_compiler_validate_and_sanitize():
    canvas = CanvasConfig(width=1920, height=1080, aspect_ratio=AspectRatio.HORIZONTAL_16_9)
    timeline = TimelineData(canvas=canvas, duration_seconds=20.0, tracks=[])

    raw_plan = {
        "id": "plan_test_1",
        "project_id": "proj_1",
        "user_prompt": "Trim intro and convert to tiktok",
        "summary": "Trim and reframe",
        "actions": [
            {
                "action_type": "APPLY_ASPECT_RATIO",
                "description": "Convert to vertical 9:16",
                "parameters": {"aspect_ratio": "9:16"}
            },
            {
                "action_type": "REMOVE_INTERVAL",
                "description": "Remove first 5 seconds",
                "parameters": {"start_sec": -2.0, "end_sec": 35.0}  # Out of bounds!
            },
            {
                "action_type": "INVALID_UNKNOWN_ACTION",
                "description": "Hallucinated action",
                "parameters": {}
            }
        ]
    }

    validated = EditPlanCompiler.validate_plan(raw_plan, timeline)
    # Invalid action should be discarded
    assert len(validated.actions) == 2

    # Clamped bounds: start_sec should be >= 0.0, end_sec <= 20.0
    remove_act = next(a for a in validated.actions if a.action_type == EditActionType.REMOVE_INTERVAL)
    assert remove_act.parameters["start_sec"] == 0.0
    assert remove_act.parameters["end_sec"] == 20.0

    # Aspect ratio should normalize dimensions
    aspect_act = next(a for a in validated.actions if a.action_type == EditActionType.APPLY_ASPECT_RATIO)
    assert aspect_act.parameters["width"] == 1080
    assert aspect_act.parameters["height"] == 1920


def test_compiler_apply_plan_non_destructive():
    canvas = CanvasConfig(width=1920, height=1080, aspect_ratio=AspectRatio.HORIZONTAL_16_9)
    video_track = Track(
        id="t_video",
        name="Main Video",
        type=TrackType.VIDEO,
        order=0,
        clips=[
            Clip(
                id="c1",
                asset_id="asset_1",
                timeline_in=0.0,
                timeline_out=15.0,
                source_in=0.0,
                source_out=15.0
            )
        ]
    )
    initial_tl = TimelineData(canvas=canvas, duration_seconds=15.0, tracks=[video_track])

    plan = ProposedEditPlan(
        id="p1",
        project_id="proj_1",
        user_prompt="Reframe 9:16 and remove 5-10s",
        summary="Test edit",
        actions=[
            EditAction(
                action_type=EditActionType.APPLY_ASPECT_RATIO,
                description="Make 9:16",
                parameters={"aspect_ratio": "9:16", "width": 1080, "height": 1920}
            ),
            EditAction(
                action_type=EditActionType.REMOVE_INTERVAL,
                description="Remove 5 to 10s",
                parameters={"start_sec": 5.0, "end_sec": 10.0}
            ),
            EditAction(
                action_type=EditActionType.ADD_CAPTION_TRACK,
                description="Add subtitles",
                parameters={"style_preset": "pop"}
            )
        ]
    )

    new_tl = EditPlanCompiler.apply_plan(plan, initial_tl)

    # 1. Non-destructive: original timeline should NOT be modified
    assert initial_tl.canvas.aspect_ratio == AspectRatio.HORIZONTAL_16_9
    assert initial_tl.duration_seconds == 15.0
    assert len(initial_tl.tracks[0].clips) == 1

    # 2. New timeline should have applied actions
    assert new_tl.canvas.aspect_ratio == AspectRatio.VERTICAL_9_16
    assert new_tl.canvas.width == 1080
    assert new_tl.canvas.height == 1920
    # Excised 5s from 15s clip -> remaining duration is 10s
    assert new_tl.duration_seconds == 10.0
    # Clip was split around the interval into 2 clips
    assert len(new_tl.tracks[0].clips) == 2
    # Caption track was created
    assert any(t.type == TrackType.CAPTION for t in new_tl.tracks)


@pytest.mark.asyncio
async def test_ai_plan_api_lifecycle():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create a project
        p_res = await client.post(
            "/api/v1/projects",
            json={
                "title": "AI Editing Test Project",
                "description": "Integration test for Phase 3",
                "aspect_ratio": "16:9"
            }
        )
        assert p_res.status_code == 201
        project_id = p_res.json()["id"]

        # 2. Generate edit plan from prompt
        gen_res = await client.post(
            "/api/v1/edits/generate-plan",
            json={
                "project_id": project_id,
                "user_prompt": "Remove dead silences, add animated captions, and reframe for TikTok"
            }
        )
        assert gen_res.status_code == 200
        plan_data = gen_res.json()
        assert plan_data["project_id"] == project_id
        assert plan_data["status"] == "pending_approval"
        assert len(plan_data["actions"]) >= 2
        plan_id = plan_data["id"]

        # 3. Apply the edit plan
        apply_res = await client.post(f"/api/v1/edits/plans/{plan_id}/apply")
        assert apply_res.status_code == 200
        apply_data = apply_res.json()
        assert apply_data["status"] == "applied"
        assert apply_data["timeline"]["version"] == 2
        assert apply_data["applied_actions_count"] >= 2

        # 4. Verify updated timeline has canvas changed to 9:16
        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        assert tl_res.status_code == 200
        active_tl = tl_res.json()
        assert active_tl["version"] == 2
        assert active_tl["tracks_data"]["canvas"]["aspect_ratio"] == "9:16"

        # 5. Generate another plan and test rejection
        gen_res2 = await client.post(
            "/api/v1/edits/generate-plan",
            json={
                "project_id": project_id,
                "user_prompt": "Trim intro"
            }
        )
        assert gen_res2.status_code == 200
        plan_id_2 = gen_res2.json()["id"]

        reject_res = await client.post(f"/api/v1/edits/plans/{plan_id_2}/reject")
        assert reject_res.status_code == 200
        assert reject_res.json()["status"] == "rejected"


@pytest.mark.asyncio
async def test_format_preset_api_lifecycle():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create project
        p_res = await client.post(
            "/api/v1/projects",
            json={"title": "Preset Test", "aspect_ratio": "16:9"}
        )
        assert p_res.status_code == 201
        project_id = p_res.json()["id"]

        # Apply 9:16 vertical preset
        preset_res = await client.post(
            "/api/v1/edits/apply-format-preset",
            json={"project_id": project_id, "preset": "9:16"}
        )
        assert preset_res.status_code == 200
        data = preset_res.json()
        assert data["dimensions"] == "1080x1920"
        assert data["aspect_ratio"] == "9:16"
        assert data["timeline"]["version"] == 2

        # Verify active timeline updated
        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        assert tl_res.status_code == 200
        assert tl_res.json()["tracks_data"]["canvas"]["width"] == 1080
        assert tl_res.json()["tracks_data"]["canvas"]["height"] == 1920


@pytest.mark.asyncio
async def test_common_editing_instructions_nlp():
    """Verify common editing natural language instructions map to expected actions."""
    provider = MockLLMProvider()
    timeline_mock = {
        "duration_seconds": 60.0,
        "canvas": {"width": 1920, "height": 1080, "aspect_ratio": "16:9"},
        "tracks": []
    }
    project_mock = {"project_id": "proj_p8", "title": "NL Test"}

    # 1. "Remove the first 10 seconds."
    p1 = await provider.generate_edit_plan("Remove the first 10 seconds.", timeline_mock, [], project_mock)
    act1 = next(a for a in p1["actions"] if a["action_type"] == "REMOVE_INTERVAL")
    assert act1["parameters"]["start_sec"] == 0.0
    assert act1["parameters"]["end_sec"] == 10.0

    # 2. "Create a 30-second highlight."
    p2 = await provider.generate_edit_plan("Create a 30-second highlight.", timeline_mock, [], project_mock)
    act2 = next(a for a in p2["actions"] if a["action_type"] == "CREATE_HIGHLIGHT")
    assert act2["parameters"]["target_duration_sec"] == 30.0

    # 3. "Mute the original audio."
    p3 = await provider.generate_edit_plan("Mute the original audio.", timeline_mock, [], project_mock)
    act3 = next(a for a in p3["actions"] if a["action_type"] == "MUTE_AUDIO")
    assert act3["parameters"]["muted"] is True

    # 4. "Resize this video to 9:16."
    p4 = await provider.generate_edit_plan("Resize this video to 9:16.", timeline_mock, [], project_mock)
    act4 = next(a for a in p4["actions"] if a["action_type"] == "APPLY_ASPECT_RATIO")
    assert act4["parameters"]["aspect_ratio"] == "9:16"


@pytest.mark.asyncio
async def test_ambiguous_instruction_and_clarification_enforcement():
    """Ambiguous instructions prompt for clarification and cannot be applied without clarification."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create project
        p_res = await client.post("/api/v1/projects", json={"title": "Ambiguous Test", "aspect_ratio": "16:9"})
        assert p_res.status_code == 201
        project_id = p_res.json()["id"]

        # Ambiguous instruction
        gen_res = await client.post(
            "/api/v1/edits/generate-plan",
            json={
                "project_id": project_id,
                "user_prompt": "make it better"
            }
        )
        assert gen_res.status_code == 200
        plan = gen_res.json()
        assert plan["needs_clarification"] is True
        assert plan["status"] == "clarification_needed"
        assert plan["clarification_question"] is not None
        assert "specify" in plan["clarification_question"].lower()
        plan_id = plan["id"]

        # Applying a plan that requires clarification must fail with 400
        apply_res = await client.post(f"/api/v1/edits/plans/{plan_id}/apply")
        assert apply_res.status_code == 400
        assert "clarification" in apply_res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_follow_up_instructions_with_parent_plan():
    """Follow-up instructions modify and accumulate upon existing edit plans."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create project
        p_res = await client.post("/api/v1/projects", json={"title": "FollowUp Test", "aspect_ratio": "16:9"})
        assert p_res.status_code == 201
        project_id = p_res.json()["id"]

        # Initial instruction: resize to 9:16
        plan1_res = await client.post(
            "/api/v1/edits/generate-plan",
            json={
                "project_id": project_id,
                "user_prompt": "Resize this video to 9:16."
            }
        )
        assert plan1_res.status_code == 200
        plan1 = plan1_res.json()
        assert any(a["action_type"] == "APPLY_ASPECT_RATIO" for a in plan1["actions"])
        plan1_id = plan1["id"]

        # Follow-up instruction: mute original audio (referencing parent_plan_id)
        plan2_res = await client.post(
            "/api/v1/edits/generate-plan",
            json={
                "project_id": project_id,
                "user_prompt": "Also mute the original audio.",
                "parent_plan_id": plan1_id
            }
        )
        assert plan2_res.status_code == 200
        plan2 = plan2_res.json()
        assert plan2["parent_plan_id"] == plan1_id
        action_types = [a["action_type"] for a in plan2["actions"]]
        assert "APPLY_ASPECT_RATIO" in action_types
        assert "MUTE_AUDIO" in action_types

        # Apply the cumulative follow-up plan
        apply_res = await client.post(f"/api/v1/edits/plans/{plan2['id']}/apply")
        assert apply_res.status_code == 200
        assert apply_res.json()["status"] == "applied"


def test_malicious_and_untrusted_ai_output_sanitizer():
    """Verify that dangerous code patterns are rejected or sanitized and never executed."""
    canvas = CanvasConfig(width=1920, height=1080, aspect_ratio=AspectRatio.HORIZONTAL_16_9)
    timeline = TimelineData(canvas=canvas, duration_seconds=20.0, tracks=[])

    malicious_plan = {
        "id": "plan_evil",
        "project_id": "proj_1",
        "user_prompt": "__import__('os').system('rm -rf /')",
        "summary": "Malicious exploit attempt",
        "actions": [
            {
                "action_type": "APPLY_ASPECT_RATIO",
                "description": "exec('import subprocess; subprocess.run([\"ls\"])')",
                "parameters": {
                    "aspect_ratio": "9:16",
                    "payload": "__import__('os').system('touch /tmp/hacked')"
                }
            },
            {
                "action_type": "REMOVE_INTERVAL",
                "description": "Valid cut",
                "parameters": {"start_sec": 1.0, "end_sec": 5.0}
            }
        ]
    }

    validated = EditPlanCompiler.validate_plan(malicious_plan, timeline)
    # The malicious action containing code injection pattern is dropped
    assert len(validated.actions) == 1
    assert validated.actions[0].action_type == EditActionType.REMOVE_INTERVAL
    assert any("suspicious command pattern" in w for w in validated.validation_warnings)


@pytest.mark.asyncio
async def test_rejected_plan_preserves_original_project():
    """Verify that rejecting a proposed plan never alters the active project timeline."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Rejection Preservation", "aspect_ratio": "16:9"})
        assert p_res.status_code == 201
        project_id = p_res.json()["id"]

        # Initial timeline version
        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        initial_version = tl_res.json()["version"]

        # Propose radical edit
        plan_res = await client.post(
            "/api/v1/edits/generate-plan",
            json={"project_id": project_id, "user_prompt": "Remove the first 10 seconds and reframe to 9:16"}
        )
        assert plan_res.status_code == 200
        plan_id = plan_res.json()["id"]

        # Reject it
        rej_res = await client.post(f"/api/v1/edits/plans/{plan_id}/reject")
        assert rej_res.status_code == 200
        assert rej_res.json()["status"] == "rejected"

        # Verify timeline version and canvas are completely unchanged
        tl_after = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        assert tl_after.json()["version"] == initial_version
        assert tl_after.json()["tracks_data"]["canvas"]["aspect_ratio"] == "16:9"


@pytest.mark.asyncio
async def test_ai_provider_failure_handling(monkeypatch):
    """Simulate provider exception/timeout and ensure it handles gracefully with HTTP 502."""
    from apps.api.src.ai.providers.mock_provider import MockLLMProvider

    async def mock_timeout_generate(*args, **kwargs):
        raise TimeoutError("AI provider upstream connection timed out after 30s")

    monkeypatch.setattr(MockLLMProvider, "generate_edit_plan", mock_timeout_generate)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Timeout Test", "aspect_ratio": "16:9"})
        assert p_res.status_code == 201
        project_id = p_res.json()["id"]

        fail_res = await client.post(
            "/api/v1/edits/generate-plan",
            json={"project_id": project_id, "user_prompt": "Resize this video to 9:16."}
        )
        assert fail_res.status_code == 502
        assert "timed out" in fail_res.json()["detail"].lower()


