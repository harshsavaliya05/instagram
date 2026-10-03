import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Role = Literal["super_admin", "manager", "employee"]
USERNAME_RE = re.compile(r"^[a-z0-9_.]{1,64}$")


def clean_username(v: str) -> str:
    v = v.strip().lower().replace(" ", "_")
    if not USERNAME_RE.match(v):
        raise ValueError("Only letters, numbers, dot and underscore allowed.")
    return v


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: Role


class UserOut(BaseModel):
    id: int
    username: str
    role: Role
    active: bool


class UserCreate(BaseModel):
    username: str
    password: str = Field(min_length=8, max_length=128)
    role: Literal["super_admin", "manager", "employee"] = "manager"

    _u = field_validator("username")(lambda v: clean_username(v))


class PasswordReset(BaseModel):
    password: str = Field(min_length=8, max_length=128)


class TargetCreate(BaseModel):
    username: str

    _u = field_validator("username")(lambda v: clean_username(v))


class TargetRename(BaseModel):
    username: str

    _u = field_validator("username")(lambda v: clean_username(v))


class TargetOut(BaseModel):
    id: int
    username: str
    status: str
    posts: int
    followers: str
    following: str
    bio: str
    avatar_url: str
    monitor: str
    last_check: str
    last_activity: str


class MonitorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    login_user: str = Field(min_length=1, max_length=128)
    login_pass: str = Field(min_length=1, max_length=256)


class WebLoginIn(BaseModel):
    """Website-driven login. Password is used once, never stored."""

    login_user: str = Field(min_length=1, max_length=128)
    login_pass: str = Field(min_length=1, max_length=256)
    code: str | None = Field(default=None, max_length=16)
    choice: int | None = Field(default=None, ge=0, le=20)


class MonitorOut(BaseModel):
    id: int
    name: str
    login_user: str
    status: str
    last_check: str
    targets: list[str] = []


class ScheduleIn(BaseModel):
    day_interval: int = Field(ge=5, le=720)
    night_interval: int = Field(ge=5, le=720)
    gap_min: int = Field(ge=0, le=120)
    gap_max: int = Field(ge=0, le=120)
    fixed_times: str = Field(default="", max_length=256)
    day_start: str = Field(default="07:00", pattern=r"^\d{2}:\d{2}$")
    night_start: str = Field(default="23:00", pattern=r"^\d{2}:\d{2}$")
