"""Pydantic schemas for the admin dashboard API."""

from pydantic import BaseModel, EmailStr, Field


class AdminOut(BaseModel):
    id: int
    email: str
    name: str | None = None
    role: str
    is_active: bool
    last_login_at: str | None = None
    created_at: str | None = None

    @classmethod
    def from_model(cls, admin) -> "AdminOut":
        return cls(
            id=admin.id,
            email=admin.email,
            name=admin.name,
            role=admin.role,
            is_active=admin.is_active,
            last_login_at=admin.last_login_at.isoformat() if admin.last_login_at else None,
            created_at=admin.created_at.isoformat() if admin.created_at else None,
        )


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=10, max_length=200)


class TeamCreateRequest(BaseModel):
    email: EmailStr
    name: str | None = Field(default=None, max_length=200)
    role: str = Field(default="admin", pattern="^(super_admin|admin|viewer)$")
    password: str = Field(min_length=10, max_length=200)
    is_active: bool = True


class TeamUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    role: str | None = Field(default=None, pattern="^(super_admin|admin|viewer)$")
    is_active: bool | None = None


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=10, max_length=200)


class IssueUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=5000)
    category: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=255)
    urgency: str | None = Field(default=None, pattern="^(low|medium|high|critical|unknown)$")


class AssignRequest(BaseModel):
    assignee_id: int | None = None


class StatusRequest(BaseModel):
    status: str = Field(pattern="^(new|assigned|in_progress|waiting|resolved|closed)$")
    note: str | None = Field(default=None, max_length=1000)


class ResolveRequest(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class ReopenRequest(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class CommentCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=5000)