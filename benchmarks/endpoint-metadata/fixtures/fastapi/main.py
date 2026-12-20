from typing import Optional

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Security
from fastapi.security import HTTPBearer, OAuth2PasswordBearer
from pydantic import BaseModel

app = FastAPI()
router = APIRouter(prefix="/v1")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")
bearer = HTTPBearer()


class ItemIn(BaseModel):
    name: str


class Item(BaseModel):
    id: int
    name: str


def get_current_user(token: str = Depends(oauth2_scheme)):
    user = decode(token)
    if user is None:
        raise HTTPException(status_code=401, detail="invalid token")
    return user


def rate_limit():
    ...


@router.get("/health")
def health():
    return {"ok": True}


@router.get("/me", dependencies=[Depends(get_current_user)])
def me():
    return {}


@router.get("/secure", dependencies=[Security(oauth2_scheme)])
def secure():
    return {}


@router.post("/items", status_code=201, response_model=Item, dependencies=[Depends(get_current_user), Depends(rate_limit)])
def create_item(item: ItemIn) -> Item:
    return Item(id=1, name=item.name)


@router.delete("/items/{item_id}", status_code=204, dependencies=[Depends(bearer)])
def delete_item(item_id: int):
    return None


@router.get("/items/{item_id}", response_model=Item)
def read_item(item_id: int) -> Item:
    return Item(id=item_id, name="x")


app.include_router(router)
