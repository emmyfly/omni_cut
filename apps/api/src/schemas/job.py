from typing import Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, ConfigDict


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: Optional[str] = None
    task_type: str
    status: str
    progress_percentage: int
    result_data: Dict[str, Any]
    error_message: Optional[str]
    created_at: datetime
