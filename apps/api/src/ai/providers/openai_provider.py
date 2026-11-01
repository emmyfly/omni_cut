import json
import uuid
import httpx
from typing import Dict, Any, List
from apps.api.src.ai.base_provider import BaseLLMProvider
from apps.api.src.ai.prompt_templates import SYSTEM_EDIT_PLANNER_PROMPT


class OpenAIProvider(BaseLLMProvider):
    """
    OpenAI GPT-4o integration for natural-language video edit plan compilation.
    Uses async httpx with JSON response formatting.
    """

    def __init__(self, api_key: str, model: str = "gpt-4o"):
        self.api_key = api_key
        self.model = model

    async def generate_edit_plan(
        self,
        user_prompt: str,
        timeline_data: Dict[str, Any],
        assets: List[Dict[str, Any]],
        project_context: Dict[str, Any]
    ) -> Dict[str, Any]:
        context_payload = {
            "project": project_context,
            "timeline": {
                "duration_seconds": timeline_data.get("duration_seconds", 0),
                "canvas": timeline_data.get("canvas", {}),
                "tracks_count": len(timeline_data.get("tracks", [])),
                "tracks": [
                    {
                        "id": t.get("id"),
                        "name": t.get("name"),
                        "type": t.get("type"),
                        "clips_count": len(t.get("clips", []))
                    }
                    for t in timeline_data.get("tracks", [])
                ]
            },
            "assets": [
                {
                    "id": a.get("id"),
                    "file_name": a.get("file_name"),
                    "duration": a.get("duration_seconds")
                }
                for a in assets
            ],
            "user_instruction": user_prompt
        }

        messages = [
            {"role": "system", "content": SYSTEM_EDIT_PLANNER_PROMPT},
            {
                "role": "user",
                "content": f"Compile an edit plan for this project state:\n{json.dumps(context_payload, indent=2)}"
            }
        ]

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": self.model,
                    "messages": messages,
                    "response_format": {"type": "json_object"},
                    "temperature": 0.2
                }
            )

        if resp.status_code != 200:
            raise RuntimeError(f"OpenAI API error ({resp.status_code}): {resp.text}")

        data = resp.json()
        raw_content = data["choices"][0]["message"]["content"]
        parsed = json.loads(raw_content)

        return {
            "id": str(uuid.uuid4()),
            "project_id": project_context.get("project_id", ""),
            "user_prompt": user_prompt,
            "summary": parsed.get("summary", "AI generated plan"),
            "actions": parsed.get("actions", []),
            "estimated_duration_delta": float(parsed.get("estimated_duration_delta", 0.0)),
            "affected_tracks": parsed.get("affected_tracks", [])
        }

