import hashlib
import hmac
import time
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app.core import Order, Product, SessionLocal, User, settings, stock_count

app = FastAPI()


def verify(init_data: str) -> dict:
    d = dict(parse_qsl(init_data, keep_blank_values=True))
    got = d.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
    secret = hmac.new(b"WebAppData", settings.BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not got or not hmac.compare_digest(
            hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), got):
        raise HTTPException(401, "bad init data")
    if time.time() - int(d.get("auth_date", 0)) > 3600:
        raise HTTPException(401, "expired")
    return d


async def current_user(x_init_data: str = Header(default="")) -> dict:
    return verify(x_init_data)


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/api/products")
async def products(_: dict = Depends(current_user)):
    async with SessionLocal() as s:
        rows = (await s.scalars(select(Product).where(Product.is_active).order_by(Product.sort))).all()
        items = [{"id": p.id, "name": p.name, "tagline": p.tagline, "price_yen": p.price_yen,
                  "stock": await stock_count(s, p.id)} for p in rows]
    return {"bot": settings.BOT_USERNAME, "items": items}


@app.get("/api/product")
async def product(id: int, _: dict = Depends(current_user)):
    async with SessionLocal() as s:
        p = await s.get(Product, id)
        if p is None:
            raise HTTPException(404)
        return {"id": p.id, "name": p.name, "tagline": p.tagline, "price_yen": p.price_yen,
                "price_5": p.price_5, "price_10": p.price_10,
                "stock": await stock_count(s, id), "bot": settings.BOT_USERNAME}


@app.get("/api/me")
async def me(u: dict = Depends(current_user)):
    async with SessionLocal() as s:
        row = await s.get(User, int(u["id"]))
    return {"points": row.points if row else 0}


@app.post("/api/order")
async def create_order(product_id: int, qty: int, u: dict = Depends(current_user)):
    async with SessionLocal() as s:
        p = await s.get(Product, product_id)
        if p is None:
            raise HTTPException(404)
        if await stock_count(s, product_id) < qty:
            raise HTTPException(409, "在庫不足")
        unit = p.price_10 if qty >= 10 and p.price_10 else (p.price_5 if qty >= 5 and p.price_5 else p.price_yen)
        o = Order(user_id=int(u["id"]), product_id=product_id, qty=qty,
                  unit_price=unit, total_yen=unit * qty)
        s.add(o)
        await s.commit()
        return {"order_id": o.id, "bot": settings.BOT_USERNAME, "total": o.total_yen}


app.mount("/app", StaticFiles(directory="webapp", html=True), name="app")