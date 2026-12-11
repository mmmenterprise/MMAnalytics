from pydantic import BaseModel, ConfigDict
from typing import Optional, List, Any
from datetime import datetime

class StandardResponse(BaseModel):
    status: str
    token: Optional[str] = None
    message: Optional[str] = None

class UploadPayload(BaseModel):
    model_config = ConfigDict(extra="allow")  # unknown fields are logged, not rejected
    userID: str
    uploadType: str
    uploadTime: str
    claudeKey: Optional[str] = None
    claudeModel: Optional[str] = None
    data: Optional[List[Any]] = None

class OnboardPayload(BaseModel):
    userID: str
    storecode: Optional[str] = None
    uploadType: str
    uploadTime: str
