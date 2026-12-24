from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal, Optional

from pydantic import AfterValidator, BaseModel, Field, StringConstraints


class Visibility(str, Enum):
    private = "private"
    public = "public"
    link_shared = "link-shared"


# What people other than the owner can be given
Role = Literal["viewer", "commenter", "editor"]


class EventType(str, Enum):
    element_create = "element.create"
    element_update = "element.update"
    element_delete = "element.delete"
    element_move = "element.move"
    element_reorder = "element.reorder"
    canvas_pan = "canvas.pan"
    canvas_resize = "canvas.resize"
    whiteboard_update = "whiteboard.update"
    cursor_move = "cursor.move"


# ---------- Whiteboards ----------

def _no_nul(text: str) -> str:
    if "\0" in text:  # PostgreSQL cannot store it
        raise ValueError("Text cannot contain a NUL character.")
    return text


NoNul = AfterValidator(_no_nul)
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200), NoNul]


class WhiteboardCreate(BaseModel):
    title: Title
    slug: Optional[Annotated[str, NoNul]] = None
    visibility: Visibility = Visibility.private
    link_role: Role = "editor"
    metadata: dict[str, Any] = {}


class WhiteboardUpdate(BaseModel):
    title: Optional[Title] = None
    slug: Optional[Annotated[str, NoNul]] = None
    visibility: Optional[Visibility] = None
    link_role: Optional[Role] = None
    metadata: Optional[dict[str, Any]] = None


class WhiteboardOut(BaseModel):
    id: str
    slug: str
    title: str
    created_at: str
    updated_at: str
    owner_id: Optional[str]
    visibility: str
    link_role: Role
    metadata: dict[str, Any]
    role: Literal["viewer", "commenter", "editor", "owner"]  # yours
    can_use_agent: bool


class WhiteboardListItem(WhiteboardOut):
    owner_name: Optional[str]


class WhiteboardListOut(BaseModel):
    data: list[WhiteboardListItem]
    pagination: dict[str, int]


# ---------- Members ----------

class MemberIn(BaseModel):
    user: Annotated[str, Field(min_length=1, max_length=320, description="A username, or the email they sign in with")]
    role: Role
    can_use_agent: bool = False  # only editors can


class MemberOut(BaseModel):
    user_id: str
    username: str
    role: Role
    can_use_agent: bool
    emailed: bool = False  # told by email that the board was shared with them


# ---------- Site admin ----------

class AdminUserOut(BaseModel):
    id: str
    username: str
    emails: list[str]  # from the providers the account signs in with
    has_password: bool
    is_admin: bool
    disabled: bool
    can_use_ai: bool  # admins can always
    created_at: str
    boards: int  # owned, not deleted
    plan: str = "free"  # in force now
    plan_until: Optional[str] = None
    ai_chats: int = 0  # this month


class AdminUserUpdate(BaseModel):
    is_admin: Optional[bool] = None
    disabled: Optional[bool] = None
    can_use_ai: Optional[bool] = None
    plan: Optional[Literal["free", "pro", "team"]] = None
    plan_until: Optional[str] = None  # a date, 2027-06-30; empty for no end. Only with plan


class AdminAIOut(BaseModel):
    enabled: bool                 # the chat is on
    ready: bool                   # on, and there is a key for the model's provider
    model: str
    openai_key: Optional[str]     # the key's last 4 characters, never the key
    openai_key_from: Optional[str]     # "site" (set here) or "env"
    anthropic_key: Optional[str]
    anthropic_key_from: Optional[str]
    budget: float                 # US dollars a month; 0 for no limit
    price_in: float               # US dollars per million tokens
    price_out: float
    spend: float                  # this month so far


class AdminAIUpdate(BaseModel):
    enabled: Optional[bool] = None
    model: Optional[str] = Field(None, max_length=100)
    openai_key: Optional[str] = Field(None, max_length=500)     # "" removes the key set here
    anthropic_key: Optional[str] = Field(None, max_length=500)
    budget: Optional[float] = Field(None, ge=0, le=1_000_000)
    price_in: Optional[float] = Field(None, ge=0, le=10_000)
    price_out: Optional[float] = Field(None, ge=0, le=10_000)


class AdminBoardOut(BaseModel):
    id: str
    slug: str
    title: str
    owner_id: Optional[str]
    owner_name: Optional[str]
    visibility: str
    link_role: Role
    created_at: str
    updated_at: str
    deleted_at: Optional[str]
    people: int  # added by name
    image_bytes: int


class AdminBoardUpdate(BaseModel):
    owner: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)]


class AdminLogOut(BaseModel):
    ts: str
    actor_name: str
    action: str
    target_type: str
    target_id: str
    target_name: str
    detail: str


class AdminPage(BaseModel):
    data: list[Any]
    pagination: dict[str, int]


# ---------- Comments ----------

CommentText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000), NoNul]
Coordinate = Annotated[float, Field(ge=-1e9, le=1e9, allow_inf_nan=False)]


class ReplyIn(BaseModel):
    body: CommentText


class CommentIn(ReplyIn):
    x: Coordinate
    y: Coordinate


class ResolveIn(BaseModel):
    resolved: bool


class CommentOut(BaseModel):
    id: str
    author_id: str
    author: str
    body: str
    deleted: bool
    created_at: str
    edited_at: Optional[str]


class ThreadOut(BaseModel):
    id: str
    x: float
    y: float
    resolved: bool
    comments: list[CommentOut]


# ---------- Events ----------

class EventIn(BaseModel):
    # Optional client-chosen id: sending the same event again has no further effect
    id: Optional[Annotated[str, Field(pattern=r"^evt_[0-9a-f]{32}$")]] = None
    type: EventType
    payload: dict[str, Any] = {}


class EventsBatchIn(BaseModel):
    events: Annotated[list[EventIn], Field(max_length=500)]


class EventOut(BaseModel):
    seq: int
    id: str
    ts: str
    client_id: str
    type: str
    payload: dict[str, Any]


class EventsListOut(BaseModel):
    whiteboard_id: str
    events: list[EventOut]
    next_cursor: Optional[str]
    has_more: bool


class EventAccepted(BaseModel):
    seq: int
    id: str
    client_event_id: Optional[str] = None


class EventsBatchOut(BaseModel):
    accepted: list[EventAccepted]


# ---------- Images ----------

class ImageOut(BaseModel):
    id: str
    width: int
    height: int


# ---------- Snapshot ----------

class ElementOut(BaseModel):
    element_id: str
    type: str
    created_by: Optional[str] = None
    created_at: str
    updated_at: str
    deleted: bool
    z_index: int
    data: dict[str, Any]


class SnapshotOut(BaseModel):
    whiteboard_id: str
    seq: int
    snapshot_at: str
    elements: list[ElementOut]


# ---------- AI drawing ----------

class Viewport(BaseModel):
    """Visible canvas area, in world coordinates."""
    x: float = Field(allow_inf_nan=False)
    y: float = Field(allow_inf_nan=False)
    w: float = Field(allow_inf_nan=False)
    h: float = Field(allow_inf_nan=False)


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: Annotated[str, Field(max_length=4000)]
    element_ids: Annotated[list[str], Field(max_length=500)] = []  # elements this turn changed


class DrawIn(BaseModel):
    prompt: Annotated[str, Field(max_length=4000)]
    history: Annotated[list[ChatTurn], Field(max_length=50)] = []
    viewport: Optional[Viewport] = None


class AIUsageOut(BaseModel):
    plan: str                # free, pro or team
    unlimited: bool          # site admins
    chats: int               # used this month
    chat_limit: int          # 0 when unlimited
    tokens: int
    token_limit: int


class DrawOut(BaseModel):
    message: str
    changes: list[dict[str, Any]]
    usage: Optional[AIUsageOut] = None


class BillingOut(BaseModel):
    plan: str
    plan_until: Optional[str]          # when a paid plan ends or renews
    seats: int
    usage: AIUsageOut
    links: dict[str, str]              # pro_monthly, pro_yearly, team_monthly, team_yearly: where to pay
    portal_url: Optional[str]          # where to change or cancel a subscription
    site_spend: Optional[float] = None   # site admins only: the site's AI spending this month, US dollars
    site_budget: Optional[float] = None  # and its limit; 0 for none


# ---------- Auth ----------

class Credentials(BaseModel):
    username: Annotated[str, Field(max_length=100)]
    password: Annotated[str, Field(max_length=1000)]


class PasswordChange(BaseModel):
    current_password: Annotated[str, Field(max_length=1000)]
    new_password: Annotated[str, Field(max_length=1000)]


class UserOut(BaseModel):
    id: str
    username: str
    has_password: bool
    linked: list[str] = []  # ids of the providers this account can sign in with
    is_admin: bool = False


class ProviderOut(BaseModel):
    id: str
    name: str


class SessionOut(BaseModel):
    user: Optional[UserOut]
    allow_signup: bool
    providers: list[ProviderOut]


class TokenOut(BaseModel):
    token: str
    client_id: str  # the user's id, recorded on the events they create
