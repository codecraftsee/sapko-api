from pydantic import BaseModel
from app.schemas.types import UtcDateTime
from typing import Optional
from app.models.adoption import AdoptionStatus
from app.schemas.pet import PetResponse
from app.schemas.user import UserPublic


class AdoptionListingCreate(BaseModel):
    pet_id: str
    city: str


class AdoptionListingUpdate(BaseModel):
    city: Optional[str] = None
    status: Optional[AdoptionStatus] = None


class AdoptionListingResponse(BaseModel):
    id: str
    pet_id: str
    city: str
    status: AdoptionStatus
    created_at: UtcDateTime
    pet: Optional[PetResponse] = None
    owner: Optional[UserPublic] = None

    class Config:
        from_attributes = True
