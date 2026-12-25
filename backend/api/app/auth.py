import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Tuple
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy.orm import Session

from . import models, schemas, database

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30
REFRESH_TOKEN_EXPIRE_DAYS = 30
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")


SECRET_KEY = os.getenv("SECRET_KEY")
if SECRET_KEY is None:
    raise RuntimeError("环境变量 'SECRET_KEY' 未设置，应用无法启动。")



def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def _hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_refresh_token(db: Session, user_id: int, device_id: str = None) -> str:
    now = datetime.now(timezone.utc)
    raw_token = secrets.token_urlsafe(48)
    db.add(models.RefreshToken(
        user_id=user_id,
        token_hash=_hash_refresh_token(raw_token),
        device_id=device_id,
        created_at=now.replace(tzinfo=None),
        expires_at=(now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)).replace(tzinfo=None),
    ))
    db.commit()
    return raw_token


def validate_refresh_token(db: Session, raw_token: str):
    if not raw_token:
        return None
    row = db.query(models.RefreshToken).filter_by(
        token_hash=_hash_refresh_token(raw_token)
    ).first()
    if row is None:
        return None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if row.expires_at <= now:
        return None
    if row.replaced_by is not None:
        db.query(models.RefreshToken).filter(
            models.RefreshToken.user_id == row.user_id,
            models.RefreshToken.revoked_at.is_(None),
        ).update({"revoked_at": now})
        db.commit()
        return None
    if row.revoked_at is not None:
        return None
    user = db.query(models.User).filter_by(id=row.user_id).first()
    if user is None:
        return None
    return row, user


def rotate_refresh_token(db: Session, row: models.RefreshToken,
                         user: models.User, device_id: str = None) -> Tuple[str, str]:
    """轮换刷新令牌：作废旧令牌，签发新的 access + refresh。"""
    now = datetime.now(timezone.utc)
    new_raw = secrets.token_urlsafe(48)
    new_hash = _hash_refresh_token(new_raw)
    row.revoked_at = now.replace(tzinfo=None)
    row.replaced_by = new_hash
    db.add(models.RefreshToken(
        user_id=user.id,
        token_hash=new_hash,
        device_id=device_id or row.device_id,
        created_at=now.replace(tzinfo=None),
        expires_at=(now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)).replace(tzinfo=None),
    ))
    db.commit()
    access_token = create_access_token(data={"sub": user.username})
    return access_token, new_raw


def revoke_device_tokens(db: Session, user_id: int, device_id: str = None,
                         raw_token: str = None) -> int:
    """登出只吊销当前设备（按 device_id 或所给 refresh token 精确匹配）。"""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    q = db.query(models.RefreshToken).filter(
        models.RefreshToken.user_id == user_id,
        models.RefreshToken.revoked_at.is_(None),
    )
    if raw_token:
        q = q.filter(models.RefreshToken.token_hash == _hash_refresh_token(raw_token))
    elif device_id:
        q = q.filter(models.RefreshToken.device_id == device_id)
    else:
        return 0
    count = q.update({"revoked_at": now})
    db.commit()
    return count



def authenticate_user(db: Session, username: str, password: str) -> models.User | None:
    """
    根据用户名和密码验证用户。
    如果成功，返回用户对象；否则返回 None。
    """
    user = db.query(models.User).filter(models.User.username == username).first()
    if not user or not verify_password(password, user.hashed_password):
        return None
    return user

def create_user(db: Session, user: schemas.UserCreate) -> models.User:
    """
    创建新用户并存入数据库。
    """
    # 检查邮箱是否已被注册
    existing_email = db.query(models.User).filter(models.User.email == user.email).first()
    if existing_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该邮箱已被注册"
        )

    # 检查用户名是否已被使用
    existing_username = db.query(models.User).filter(models.User.username == user.username).first()
    if existing_username:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该用户名已被使用"
        )

    hashed_password = get_password_hash(user.password)
    db_user = models.User(username=user.username, email=user.email, hashed_password=hashed_password)
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user



def get_current_user(
    token: str = Depends(oauth2_scheme), 
    db: Session = Depends(database.get_db) 
) -> models.User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无法验证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    
    user = db.query(models.User).filter(models.User.username == username).first()
    if user is None:
        raise credentials_exception
    return user
