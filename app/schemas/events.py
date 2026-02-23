from pydantic import BaseModel
from datetime import datetime
from typing import Optional

class VAEventBase(BaseModel):
    """
    Base Pydantic schema containing all the fields logic expects.
    Used for shared validation rules between creating and reading events.
    """
    # --- EventOutput_v200 fields ---
    vas_id: str
    channel_id: int
    app_id: int
    event_id: int
    num_zones: Optional[int] = None
    zone_ids: Optional[str] = None
    clip_size: Optional[int] = None
    clip_name: Optional[str] = None
    instance_id: int
    start_timestamp: int
    end_timestamp: int
    event_priority: int
    object_info: str
    event_msg: str
    event_action: str
    result_flag: Optional[int] = None
    object_property_1: int
    object_property_2: int
    object_property_3: int
    object_property_4: int
    no_of_snaps: Optional[int] = None

    # Path to the image file
    image_path: Optional[str] = None
    event_info_json: Optional[dict] = None
    event_extra_data_json: Optional[dict] = None

class VAEventCreate(VAEventBase):
    """Schema used when saving a new event (currently handled by the TCP thread)."""
    pass

class VAEventResponse(VAEventBase):
    """
    Schema used for API responses.
    Adds the database ID and timestamps which are generated after saving.
    """
    id: int
    sent_status: int
    sent_at: Optional[datetime] = None
    created_at: datetime

    class Config:
        # Allows Pydantic to read data directly from SQLAlchemy model objects
        from_attributes = True
        # Note: image_path is used to point to the file on disk instead of binary data
