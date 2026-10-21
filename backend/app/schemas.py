import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Role = Literal["super_admin", "manager", "employee"]
USERNAME_RE = re.compile(r"^[a-z0-9_.]{1,64}$")
PASSWORD_RULE = (
    "Password must be at least 8 characters and include 1 uppercase letter, "
    "1 number and 1 special character."
)


def validate_password_strength(v: str) -> str:
    if len(v) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if not re.search(r"[A-Z]", v):
        raise ValueError("Password must include at least 1 uppercase letter.")
    if not re.search(r"\d", v):
        raise ValueError("Password must include at least 1 number.")
    if not re.search(r"[^A-Za-z0-9\s]", v):
        raise ValueError("Password must include at least 1 special character.")
    return v


def clean_username(v: str) -> str:
    v = v.strip().lower().replace(" ", "_")
    if not USERNAME_RE.match(v):
        raise ValueError("Only letters, numbers, dot and underscore allowed.")
    return v


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    # Optional second shared secret, checked only after the password is valid.
    # Empty/omitted on the first request; the frontend asks for it next.
    security_key: str | None = Field(default=None, max_length=128)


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
    _pw = field_validator("password")(validate_password_strength)


class PasswordReset(BaseModel):
    password: str = Field(min_length=8, max_length=128)

    _pw = field_validator("password")(validate_password_strength)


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

    @field_validator("name")
    @classmethod
    def safe_name(cls, v: str) -> str:
        if not re.match(r"^[A-Za-z0-9 _.-]{1,64}$", v.strip()):
            raise ValueError("Session name may contain letters, numbers, space, dot, dash and underscore.")
        return v.strip()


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


_HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class ScheduleIn(BaseModel):
    day_interval: int = Field(ge=5, le=720)
    night_interval: int = Field(ge=5, le=720)
    gap_min: int = Field(ge=0, le=120)
    gap_max: int = Field(ge=0, le=120)
    fixed_times: str = Field(default="", max_length=256)
    day_start: str = Field(default="07:00", pattern=_HHMM)
    night_start: str = Field(default="23:00", pattern=_HHMM)

    @field_validator("fixed_times")
    @classmethod
    def valid_fixed_times(cls, v: str) -> str:
        items = [t.strip() for t in v.split(",") if t.strip()]
        if len(items) > 48:
            raise ValueError("Too many fixed times.")
        for t in items:
            if not re.match(_HHMM, t):
                raise ValueError(f"Fixed time {t!r} must look like 14:30.")
        return ",".join(items)

    @model_validator(mode="after")
    def ordered_gap(self):
        # The scheduler swaps these too, but rejecting the typo at the edge
        # keeps stored settings honest and avoids surprising live changes.
        if self.gap_max < self.gap_min:
            raise ValueError("gap_max must be greater than or equal to gap_min.")
        return self
