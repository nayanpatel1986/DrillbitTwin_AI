import os

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from database import get_db
from db_models import User, UserRole
from .utils import verify_password, get_password_hash, create_access_token
from pydantic import BaseModel, field_validator
from datetime import timedelta
from typing import Optional

router = APIRouter(prefix="/auth", tags=["authentication"])

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")

def normalize_role_text(value) -> str:
    """One spelling for a role. Older databases hold 'Admin', ' viewer ' or 'UserRole.VIEWER'."""
    text = str(getattr(value, "value", value) or "").strip().lower()
    return text.removeprefix("userrole.")


class Token(BaseModel):
    access_token: str
    token_type: str
    username: str
    role: str

class PinVerify(BaseModel):
    pin: str

class UserCreate(BaseModel):
    username: str
    email: str
    password: str
    role: Optional[str] = None

class UserResponse(BaseModel):
    username: str
    email: str
    role: str

    model_config = {"from_attributes": True}

    @field_validator("role", mode="before")
    @classmethod
    def one_spelling(cls, value):
        return normalize_role_text(value)


def _ensure_unique_user_fields(user: UserCreate, db: Session):
    existing_username = db.query(User).filter(User.username == user.username).first()
    if existing_username:
        raise HTTPException(status_code=400, detail="Username already registered")

    existing_email = db.query(User).filter(User.email == user.email).first()
    if existing_email:
        raise HTTPException(status_code=400, detail="Email already registered")


def _create_user_record(user: UserCreate, db: Session, role: str) -> User:
    new_user = User(
        username=user.username,
        email=user.email,
        hashed_password=get_password_hash(user.password),
        role=role,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return new_user


def _normalize_role(role: Optional[str], default: str = UserRole.VIEWER.value) -> str:
    if role is None:
        return default

    normalized = role.strip().lower()
    valid_roles = {item.value for item in UserRole}
    if normalized not in valid_roles:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid role. Allowed roles: {', '.join(sorted(valid_roles))}",
        )
    return normalized

@router.post("/register", response_model=UserResponse)
def register(user: UserCreate, db: Session = Depends(get_db)):
    _ensure_unique_user_fields(user, db)
    ENV = os.getenv("ENV", "development").lower()
    user_count = db.query(User).count()
    
    # SECURITY: Disable public registration in production after the initial bootstrap user.
    # Once an admin exists, new users must be created through the authenticated admin flow.
    if ENV == "production":
        if user_count > 0:
             raise HTTPException(status_code=403, detail="Public registration disabled. Contact system administrator.")
        
    # Bootstrap the first user as admin so the system can be configured.
    # All subsequent public registrations, when allowed, are viewers.
    role = UserRole.ADMIN.value if user_count == 0 else UserRole.VIEWER.value
    return _create_user_record(user, db, role)

@router.post("/login", response_model=Token)
async def login(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == form_data.username).first()
    if not user or user.is_active is False or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    return _session_for(user)


def _session_for(user: User) -> dict:
    from .utils import ACCESS_TOKEN_EXPIRE_MINUTES
    return {
        "access_token": create_access_token(
            data={"sub": user.username, "role": role_of(user)},
            expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
        ),
        "token_type": "bearer",
        "username": user.username,
        "role": role_of(user),
    }


@router.post("/kiosk-login", response_model=Token)
def kiosk_login(request: Request, db: Session = Depends(get_db)):
    """Signs the rig PC's own screen in without a password. Off unless KIOSK_USERNAME is set in config.env.

    Only the computer the application runs on may use it: nginx overwrites X-Real-IP with the address that really
    connected, so another machine on the rig network cannot pretend to be this one. Administrators are never signed in
    this way.
    """
    username = os.getenv("KIOSK_USERNAME", "").strip()
    source = request.headers.get("x-real-ip") or (request.client.host if request.client else "")
    if not username or source not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403, detail="Automatic sign-in is not available on this computer. Please sign in.")
    user = db.query(User).filter(User.username == username).first()
    if user is None or not user.is_active or role_of(user) == UserRole.ADMIN.value:
        raise HTTPException(status_code=403, detail="Automatic sign-in is not set up correctly. Please sign in.")
    return _session_for(user)


async def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    # Simple decode, in real app verify sub
    from jose import JWTError, jwt
    from .utils import SECRET_KEY, ALGORITHM
    
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    
    user = db.query(User).filter(User.username == username).first()
    if user is None or user.is_active is False:
        raise credentials_exception
    return user


def role_of(user) -> str:
    return normalize_role_text(getattr(user, "role", None))


def require_admin(current_user: User = Depends(get_current_user)):
    if role_of(current_user) != UserRole.ADMIN.value:
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


def require_operator_or_admin(current_user: User = Depends(get_current_user)):
    if role_of(current_user) not in {UserRole.ADMIN.value, UserRole.OPERATOR.value}:
        raise HTTPException(status_code=403, detail="Operator or admin access required")
    return current_user

@router.get("/users", response_model=list[UserResponse])
def get_users(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return db.query(User).all()


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    user: UserCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    _ensure_unique_user_fields(user, db)
    role = _normalize_role(user.role)
    return _create_user_record(user, db, role=role)


@router.delete("/users/{username}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    username: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    target = db.query(User).filter(User.username == username).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    if target.username == current_user.username:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")

    if role_of(target) == UserRole.ADMIN.value:
        admin_count = sum(role_of(user) == UserRole.ADMIN.value for user in db.query(User).all())
        if admin_count <= 1:
            raise HTTPException(status_code=400, detail="Cannot delete the last admin user")

    db.delete(target)
    db.commit()

@router.post("/verify-pin")
def verify_pin(data: PinVerify, user: User = Depends(require_operator_or_admin)):
    """Checks the manager PIN. Needs a signed-in operator and locks after repeated wrong attempts: the PIN is short."""
    from services.plc_write_policy import check_pin
    check_pin(user.username, data.pin)
    return {"success": True}
