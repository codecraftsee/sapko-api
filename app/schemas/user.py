from pydantic import BaseModel, EmailStr
from app.schemas.types import UtcDateTime
from typing import Optional
from app.models.user import UserRole


class UserResponse(BaseModel):
    id: str
    email: EmailStr
    full_name: Optional[str] = None
    phone: Optional[str] = None
    city: Optional[str] = None
    role: UserRole
    is_active: bool
    is_verified: bool
    created_at: UtcDateTime

    class Config:
        from_attributes = True


class UserUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    city: Optional[str] = None


class UserPublic(BaseModel):
    id: str
    full_name: Optional[str] = None
    phone: Optional[str] = None
    # Null for anonymous viewers of public listings (see without_contact).
    email: Optional[EmailStr] = None
    city: Optional[str] = None

    class Config:
        from_attributes = True

    def without_contact(self) -> "UserPublic":
        return self.model_copy(update={"phone": None, "email": None})
