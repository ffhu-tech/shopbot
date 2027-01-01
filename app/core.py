import datetime as dt
import json
import os
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot
from aiogram.types import TelegramObject
from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import (BigInteger, Boolean, DateTime, ForeignKey, Integer,
                        String, Text, UniqueConstraint, func, select, text)
from sqlalchemy.dialects.postgresql import ARRAY, BYTEA
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

FIELD_LABELS = {"login_id": "ID", "password": "パスワード", "email": "メール",
                "email_pass": "メールPW", "token": "トークン",
                "2fa_secret": "2FAシード", "note": "備考"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    BOT_TOKEN: str
    FERNET_KEY: str
    DATABASE_URL: str
    ADMIN_IDS: str = ""
    CHANNEL_ID: str = ""
    SHOP_NAME: str = "N-SNS"
    BOT_USERNAME: str = ""
    WEBAPP_URL: str = "https://example.com/app/"
    PAYPAY_LINK: str = "https://pay.paypay.ne.jp/xxxx"
    WEB_PORT: int = int(os.getenv("PORT", "8080"))

    @property
    def admins(self) -> list[int]:
        return [int(x) for x in self.ADMIN_IDS.replace(" ", "").split(",") if x]


settings = Settings()
_f = Fernet(settings.FERNET_KEY)


def enc(d: dict) -> bytes:
    return _f.encrypt(json.dumps(d, ensure_ascii=False).encode())


def dec(b: bytes) -> dict:
    return json.loads(_f.decrypt(b))


class Base(DeclarativeBase):
    pass


engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str | None] = mapped_column(String(64))
    first_name: Mapped[str | None] = mapped_column(String(128))
    points: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    referrer_id: Mapped[int | None] = mapped_column(BigInteger)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    tagline: Mapped[str | None] = mapped_column(String(128))
    price_yen: Mapped[int] = mapped_column(Integer)
    price_5: Mapped[int | None] = mapped_column(Integer)
    price_10: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Stock(Base):
    __tablename__ = "stock"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    payload_enc: Mapped[bytes] = mapped_column(BYTEA)
    status: Mapped[str] = mapped_column(String(16), default="available", server_default="available")
    reserved_by: Mapped[int | None] = mapped_column(BigInteger)
    reserved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    order_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    product_id: Mapped[int] = mapped_column(Integer)
    qty: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[int] = mapped_column(Integer)
    total_yen: Mapped[int] = mapped_column(Integer)
    method: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    charge_id: Mapped[str | None] = mapped_column(String(128))
    stock_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    guarantee_until: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PointLedger(Base):
    __tablename__ = "point_ledger"
    __table_args__ = (UniqueConstraint("user_id", "reason", "order_id"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    delta: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(32))
    order_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))
    order_id: Mapped[int | None] = mapped_column(BigInteger)
    body: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open", server_default="open")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


SEED = [("basic", "ベーシック", "2026年作成・価格重視", 480, 440, 400),
        ("old_std", "OLDスタンダード", "2007〜2025年作成・売れ筋", 1280, 1180, 1080),
        ("old_prem", "OLDプレミアム", "2007〜2025年作成・日本運用済み", 2480, 2280, 2080)]


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with SessionLocal() as s:
        if await s.scalar(select(Product).limit(1)) is None:
            for i, (code, name, tag, p1, p5, p10) in enumerate(SEED):
                s.add(Product(code=code, name=name, tagline=tag,
                              price_yen=p1, price_5=p5, price_10=p10, sort=i))
            await s.commit()


async def reserve(s, order: Order) -> list[int] | None:
    rows = (await s.execute(text(
        "SELECT id FROM stock WHERE product_id=:p AND status='available' "
        "ORDER BY id LIMIT :n FOR UPDATE SKIP LOCKED"),
        {"p": order.product_id, "n": order.qty})).scalars().all()
    if len(rows) < order.qty:
        return None
    await s.execute(text(
        "UPDATE stock SET status='reserved', reserved_by=:u, reserved_at=now(), order_id=:o "
        "WHERE id = ANY(:ids)"), {"u": order.user_id, "o": order.id, "ids": list(rows)})
    order.stock_ids = list(rows)
    return list(rows)


async def release(s, order: Order) -> None:
    if not order.stock_ids:
        return
    await s.execute(text(
        "UPDATE stock SET status='available', reserved_by=NULL, reserved_at=NULL, order_id=NULL "
        "WHERE order_id=:o AND status='reserved'"), {"o": order.id})


async def add_points(s, user_id: int, delta: int, reason: str, order_id: int | None = None) -> None:
    await s.execute(text("UPDATE users SET points=points+:d WHERE id=:u"), {"d": delta, "u": user_id})
    await s.execute(text(
        "INSERT INTO point_ledger (user_id,delta,reason,order_id) VALUES (:u,:d,:r,:o) "
        "ON CONFLICT DO NOTHING"), {"u": user_id, "d": delta, "r": reason, "o": order_id})


async def stock_count(s, product_id: int) -> int:
    return await s.scalar(select(func.count()).select_from(Stock)
                          .where(Stock.product_id == product_id, Stock.status == "available")) or 0


async def deliver(bot: Bot, order_id: int) -> None:
    async with SessionLocal() as s:
        o = await s.get(Order, order_id)
        if o is None or o.status != "paid":
            return
        chunks = []
        for sid in o.stock_ids or []:
            st = await s.get(Stock, sid)
            if st is None:
                continue
            d = dec(st.payload_enc)
            st.status = "sold"
            chunks.append("\n".join(f"{FIELD_LABELS.get(k, k)}: <code>{v}</code>"
                                    for k, v in d.items() if v))
        o.status = "delivered"
        o.guarantee_until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=24)
        await s.commit()
        uid, gu, total = o.user_id, o.guarantee_until, o.total_yen
        u = await s.get(User, uid)
        ref = u.referrer_id if u else None
    await bot.send_message(uid, f"<b>納品完了</b>（注文 #{order_id}）\n\n" + "\n\n".join(chunks) +
                                f"\n\n保証期限: {gu:%Y-%m-%d %H:%M} UTC\n"
                                "ログイン後、パスワードと2FAの再設定を推奨します。")
    if ref:
        async with SessionLocal() as s:
            await add_points(s, ref, max(1, total // 20), "referral", order_id)
            await s.commit()


async def notify_admins(bot: Bot, body: str) -> None:
    for a in settings.admins:
        try:
            await bot.send_message(a, body)
        except Exception:
            pass


async def notify_channel(bot: Bot, body: str) -> None:
    if not settings.CHANNEL_ID:
        return
    try:
        await bot.send_message(settings.CHANNEL_ID, body)
    except Exception:
        pass


class UserMiddleware(BaseMiddleware):
    async def __call__(self, handler: Callable[[TelegramObject, dict], Awaitable[Any]],
                       event: TelegramObject, data: dict) -> Any:
        tg = data.get("event_from_user")
        if tg is None:
            return await handler(event, data)
        async with SessionLocal() as s:
            u = await s.get(User, tg.id)
            if u is None:
                u = User(id=tg.id, username=tg.username, first_name=tg.first_name)
                s.add(u)
            else:
                u.username, u.first_name = tg.username, tg.first_name
            await s.commit()
            data["user"] = u
        return await handler(event, data)