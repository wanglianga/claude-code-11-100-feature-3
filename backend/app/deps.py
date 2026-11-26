from collections.abc import Callable

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import get_db
from .models import User
from .security import decode_token

bearer = HTTPBearer(auto_error=False)


async def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未登录")
    data = decode_token(creds.credentials)
    if not data:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "登录已过期，请重新登录")
    user = await db.get(User, int(data["sub"]))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户不存在")
    return user


ROLE_NAMES = {
    "planner": "项目负责人",
    "picker": "领料员",
    "cutter": "锯切员",
    "inspector": "余料验收员",
}


def role_value(role) -> str:
    return getattr(role, "value", str(role))


def require_roles(*roles: str) -> Callable:
    async def checker(user: User = Depends(current_user)) -> User:
        if role_value(user.role) not in roles:
            names = "、".join(f"{ROLE_NAMES.get(r, r)}({r})" for r in roles)
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"当前角色 {ROLE_NAMES.get(role_value(user.role), role_value(user.role))} 无权执行该操作，需要：{names}",
            )
        return user

    return checker
