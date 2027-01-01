import datetime as dt
import json
import time

import pyotp
from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, LabeledPrice, Message, PreCheckoutQuery,
                           ReplyKeyboardMarkup, WebAppInfo)
from sqlalchemy import func, select, text, update

from app.core import (FIELD_LABELS, Order, Product, SessionLocal, Stock, Ticket, User,
                      add_points, dec, deliver, enc, notify_admins, notify_channel,
                      release, reserve, settings, stock_count)

router = Router()

WELCOME = (f"このボットには何ができますか？\n{settings.SHOP_NAME}のXアカウント販売Botです。\n\n"
           "⚡ ベーシック｜2026年作成・価格重視\n"
           "🔥 OLDスタンダード｜2007〜2025年作成・売れ筋\n"
           "👑 OLDプレミアム｜2007〜2025年作成・日本運用済み\n\n"
           "全商品共通\n✓ ログイン情報+2FA認証キーを納品\n"
           "✓ 納品後24時間保証（適用条件あり）\n\n価格・在庫は /products から。")


class AddStock(StatesGroup):
    payload = State()


class Broadcast(StatesGroup):
    body = State()


class Support(StatesGroup):
    body = State()


class Guarantee(StatesGroup):
    body = State()


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="Xアカウント購入")],
        [KeyboardButton(text="2FAコード発行")],
        [KeyboardButton(text="その他"), KeyboardButton(text="購入履歴")],
        [KeyboardButton(text="ポイント管理"), KeyboardButton(text="友達紹介")],
        [KeyboardButton(text="サポート（24時間対応）")],
    ], resize_keyboard=True)


def product_list(rows) -> InlineKeyboardMarkup:
    kb = [[InlineKeyboardButton(text=f"{p.name}｜{p.price_yen:,}円", callback_data=f"p:{p.id}")]
          for p in rows]
    kb.append([InlineKeyboardButton(text="メニュー", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=kb)


def pay_methods(oid: int, total: int, stars: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Telegram Stars（{stars}）", callback_data=f"m:stars:{oid}")],
        [InlineKeyboardButton(text="PayPay送金", callback_data=f"m:paypay:{oid}")],
        [InlineKeyboardButton(text=f"ポイント（{total}pt）", callback_data=f"m:points:{oid}")],
        [InlineKeyboardButton(text="キャンセル", callback_data=f"m:cancel:{oid}")],
    ])


def is_admin(m: Message) -> bool:
    return m.from_user.id in settings.admins


@router.message(CommandStart())
async def start(m: Message, user: User, command: CommandObject):
    arg = (command.args or "").strip()
    if arg.startswith("ref_"):
        try:
            rid = int(arg[4:])
        except ValueError:
            rid = 0
        if rid and rid != user.id:
            async with SessionLocal() as s:
                await s.execute(update(User).where(User.id == user.id,
                                                   User.referrer_id.is_(None)).values(referrer_id=rid))
                await s.commit()
    if arg.startswith("pay_"):
        try:
            oid = int(arg[4:])
        except ValueError:
            oid = 0
        async with SessionLocal() as s:
            o = await s.get(Order, oid)
        if o and o.user_id == user.id and o.status == "pending":
            await m.answer(f"注文 #{oid}｜合計 <b>{o.total_yen:,}円</b>\n決済方法を選択してください。",
                           reply_markup=pay_methods(oid, o.total_yen, max(1, o.total_yen // 2)))
            return
    await m.answer(WELCOME, reply_markup=main_menu())
    await m.answer("商品一覧はこちら。", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="ミニアプリを開く", web_app=WebAppInfo(url=settings.WEBAPP_URL))]]))


@router.message(Command("menu"))
@router.message(F.text == "その他")
async def menu(m: Message):
    await m.answer("メニュー", reply_markup=main_menu())


@router.callback_query(F.data == "menu")
async def menu_cb(c: CallbackQuery):
    await c.message.answer("メニュー", reply_markup=main_menu())
    await c.answer()


@router.message(Command("products"))
@router.message(F.text == "Xアカウント購入")
async def products(m: Message):
    async with SessionLocal() as s:
        rows = (await s.scalars(select(Product).where(Product.is_active).order_by(Product.sort))).all()
    await m.answer("<b>商品を選んでください</b>", reply_markup=product_list(rows))


@router.callback_query(F.data == "back")
async def back(c: CallbackQuery):
    async with SessionLocal() as s:
        rows = (await s.scalars(select(Product).where(Product.is_active).order_by(Product.sort))).all()
    await c.message.edit_text("<b>商品を選んでください</b>", reply_markup=product_list(rows))
    await c.answer()


@router.callback_query(F.data.startswith("p:"))
async def detail(c: CallbackQuery):
    pid = int(c.data[2:])
    async with SessionLocal() as s:
        p = await s.get(Product, pid)
        n = await stock_count(s, pid)
    if p is None:
        await c.answer("商品がありません", show_alert=True)
        return
    lines = [f"<b>{p.name}</b>"]
    if p.tagline:
        lines.append(p.tagline)
    lines += ["", f"通常1個 {p.price_yen:,}円"]
    if p.price_5:
        lines.append(f"5個以上 {p.price_5:,}円/個")
    if p.price_10:
        lines.append(f"10個以上 {p.price_10:,}円/個")
    lines += [f"現在庫: {n}個", ""]
    lines.append("再入荷情報は販売CHをご確認ください。" if n == 0 else "数量を選んでください。")
    kb = []
    if n:
        for q in (1, 3, 5, 10):
            if q <= n:
                kb.append([InlineKeyboardButton(text=f"{q}個購入", callback_data=f"buy:{pid}:{q}")])
    kb.append([InlineKeyboardButton(text="ほかの商品を見る", callback_data="back")])
    await c.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await c.answer()


@router.callback_query(F.data.startswith("buy:"))
async def make_order(c: CallbackQuery):
    _, pid, q = c.data.split(":")
    pid, q = int(pid), int(q)
    async with SessionLocal() as s:
        p = await s.get(Product, pid)
        if p is None:
            await c.answer("商品がありません", show_alert=True)
            return
        unit = p.price_10 if q >= 10 and p.price_10 else (p.price_5 if q >= 5 and p.price_5 else p.price_yen)
        o = Order(user_id=c.from_user.id, product_id=pid, qty=q, unit_price=unit, total_yen=unit * q)
        s.add(o)
        await s.commit()
        oid, total = o.id, o.total_yen
    await c.message.edit_text(f"{p.name} × {q}個\n合計 <b>{total:,}円</b>\n決済方法を選択してください。",
                              reply_markup=pay_methods(oid, total, max(1, total // 2)))
    await c.answer()


@router.callback_query(F.data.startswith("m:cancel:"))
async def cancel(c: CallbackQuery):
    oid = int(c.data.split(":")[2])
    async with SessionLocal() as s:
        o = await s.get(Order, oid)
        if o and o.status == "pending":
            await release(s, o)
            o.status = "canceled"
            await s.commit()
    await c.message.edit_text("キャンセルしました。")
    await c.answer()


@router.callback_query(F.data.startswith("m:stars:"))
async def pay_stars(c: CallbackQuery):
    oid = int(c.data.split(":")[2])
    async with SessionLocal() as s:
        o = await s.get(Order, oid)
        if o is None or o.status != "pending":
            await c.answer("この注文は決済できません", show_alert=True)
            return
        p = await s.get(Product, o.product_id)
        if await reserve(s, o) is None:
            await c.answer("在庫が不足しました", show_alert=True)
            return
        o.method = "stars"
        await s.commit()
        qty, name, stars = o.qty, p.name, max(1, o.total_yen // 2)
    await c.bot.send_invoice(chat_id=c.from_user.id, title=f"{name} ×{qty}",
                             description=f"注文 #{oid}", payload=f"order:{oid}", currency="XTR",
                             prices=[LabeledPrice(label=f"{name} ×{qty}", amount=stars)],
                             provider_token="")
    await c.answer()


@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    await q.answer(ok=True)


@router.message(F.successful_payment)
async def on_paid(m: Message):
    oid = int(m.successful_payment.invoice_payload.split(":")[1])
    async with SessionLocal() as s:
        o = await s.get(Order, oid)
        if o:
            o.status = "paid"
            o.charge_id = m.successful_payment.telegram_payment_charge_id
            await s.commit()
    await deliver(m.bot, oid)


@router.callback_query(F.data.startswith("m:paypay:"))
async def pay_paypay(c: CallbackQuery):
    oid = int(c.data.split(":")[2])
    async with SessionLocal() as s:
        o = await s.get(Order, oid)
        if o is None or o.status != "pending":
            await c.answer("この注文は決済できません", show_alert=True)
            return
        if await reserve(s, o) is None:
            await c.answer("在庫が不足しました", show_alert=True)
            return
        o.method = "paypay"
        await s.commit()
        total = o.total_yen
    await c.message.edit_text(f"注文 #{oid} 合計 <b>{total:,}円</b>\n\n{settings.PAYPAY_LINK}\n\n"
                              "お支払い後、<b>送金完了画面のスクショ</b>を送ってください。")
    await notify_admins(c.bot, f"PayPay入金待ち: #{oid} / {total:,}円 / user {c.from_user.id}")
    await c.answer()


@router.callback_query(F.data.startswith("m:points:"))
async def pay_points(c: CallbackQuery):
    oid = int(c.data.split(":")[2])
    async with SessionLocal() as s:
        o = await s.get(Order, oid)
        u = await s.get(User, c.from_user.id)
        if o is None or o.status != "pending":
            await c.answer("この注文は決済できません", show_alert=True)
            return
        if u.points < o.total_yen:
            await c.answer(f"ポイント不足（残高 {u.points}pt）", show_alert=True)
            return
        if await reserve(s, o) is None:
            await c.answer("在庫が不足しました", show_alert=True)
            return
        o.method, o.status = "points", "paid"
        await add_points(s, u.id, -o.total_yen, "purchase", o.id)
        await s.commit()
    await deliver(c.bot, oid)
    await c.answer("ポイントで購入しました")


@router.message(Command("points"))
@router.message(F.text == "ポイント管理")
async def points(m: Message, user: User):
    await m.answer(f"保有ポイント: <b>{user.points:,}pt</b>\n1pt=1円で購入に使えます。")


@router.message(Command("ref"))
@router.message(F.text == "友達紹介")
async def ref(m: Message, user: User):
    await m.answer("紹介者には初回購入額の5%がポイントで入ります。\n\n"
                   f"https://t.me/{settings.BOT_USERNAME}?start=ref_{user.id}")


@router.message(Command("mypage"))
@router.message(F.text == "購入履歴")
async def history(m: Message, user: User):
    async with SessionLocal() as s:
        rows = (await s.scalars(select(Order).where(Order.user_id == user.id)
                                .order_by(Order.id.desc()).limit(20))).all()
    if not rows:
        await m.answer("購入履歴はまだありません。")
        return
    kb = []
    for o in rows:
        if o.status == "delivered":
            kb.append([InlineKeyboardButton(text=f"#{o.id} 納品物", callback_data=f"re:{o.id}")])
            if o.guarantee_until and o.guarantee_until > dt.datetime.now(dt.timezone.utc):
                kb.append([InlineKeyboardButton(text=f"#{o.id} 保証申請", callback_data=f"gr:{o.id}")])
    body = "\n".join(f"#{o.id} {o.status} {o.total_yen:,}円 {o.created_at:%m/%d}" for o in rows)
    await m.answer("購入履歴\n" + body, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))


@router.callback_query(F.data.startswith("re:"))
async def redeliver(c: CallbackQuery):
    oid = int(c.data.split(":")[2])
    async with SessionLocal() as s:
        o = await s.get(Order, oid)
        if o is None or o.user_id != c.from_user.id:
            await c.answer("注文がありません", show_alert=True)
            return
        chunks = []
        for sid in o.stock_ids or []:
            st = await s.get(Stock, sid)
            if st:
                d = dec(st.payload_enc)
                chunks.append("\n".join(f"{FIELD_LABELS.get(k, k)}: <code>{v}</code>"
                                        for k, v in d.items() if v))
    await c.message.answer("\n\n".join(chunks))
    await c.answer()


@router.callback_query(F.data.startswith("gr:"))
async def guarantee_start(c: CallbackQuery, state: FSMContext):
    await state.set_state(Guarantee.body)
    await state.update_data(order_id=int(c.data.split(":")[2]))
    await c.message.answer("保証申請の内容を送ってください（症状・スクショ等）。")
    await c.answer()


@router.message(Guarantee.body)
async def guarantee_body(m: Message, state: FSMContext, user: User):
    data = await state.get_data()
    await state.clear()
    async with SessionLocal() as s:
        s.add(Ticket(user_id=user.id, kind="guarantee", order_id=data.get("order_id"), body=m.text))
        await s.commit()
    await notify_admins(m.bot, f"保証申請 #{data.get('order_id')} user {user.id}\n{m.text}")
    await m.answer("保証申請を受け付けました。")


@router.message(Command("2fa"))
@router.message(F.text == "2FAコード発行")
async def pick_account(m: Message, user: User):
    async with SessionLocal() as s:
        orders = (await s.scalars(select(Order).where(Order.user_id == user.id,
                                                      Order.status == "delivered"))).all()
        kb = []
        for o in orders:
            for sid in o.stock_ids or []:
                st = await s.get(Stock, sid)
                if st:
                    label = dec(st.payload_enc).get("login_id", str(st.id))
                    kb.append([InlineKeyboardButton(text=f"#{o.id} {label}", callback_data=f"otp:{st.id}")])
    if not kb:
        await m.answer("2FAを発行できるアカウントがありません。")
        return
    await m.answer("アカウントを選択:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))


@router.callback_query(F.data.startswith("otp:"))
async def show_otp(c: CallbackQuery):
    async with SessionLocal() as s:
        st = await s.get(Stock, int(c.data.split(":")[1]))
    if st is None:
        await c.answer("見つかりません", show_alert=True)
        return
    secret = dec(st.payload_enc).get("2fa_secret")
    if not secret:
        await c.answer("2FA未設定のアカウントです", show_alert=True)
        return
    totp = pyotp.TOTP(secret)
    await c.message.edit_text(f"コード: <code>{totp.now()}</code>\n残り {totp.interval - int(time.time()) % totp.interval} 秒",
                              reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                                  [InlineKeyboardButton(text="更新", callback_data=c.data)]]))
    await c.answer()


@router.message(Command("support"))
@router.message(F.text.in_({"サポート（24時間対応）", "サポート"}))
async def support_start(m: Message, state: FSMContext):
    await state.set_state(Support.body)
    await m.answer("サポート窓口です（24時間受付）。内容を送信してください。")


@router.message(Support.body)
async def support_body(m: Message, state: FSMContext, user: User):
    await state.clear()
    async with SessionLocal() as s:
        s.add(Ticket(user_id=user.id, kind="support", body=m.text))
        await s.commit()
    await notify_admins(m.bot, f"サポート user {user.id}\n{m.text}")
    await m.answer("受け付けました。")


@router.message(Command("admin"))
async def admin_help(m: Message):
    if not is_admin(m):
        return
    await m.answer("/addstock <code> /price /stock /approve /cancel /dead /give /ban /broadcast")


@router.message(Command("addstock"))
async def addstock_start(m: Message, state: FSMContext):
    if not is_admin(m):
        return
    a = m.text.split(maxsplit=1)
    if len(a) < 2:
        await m.answer("/addstock <code>")
        return
    async with SessionLocal() as s:
        p = await s.scalar(select(Product).where(Product.code == a[1].strip()))
    if p is None:
        await m.answer("コード不正")
        return
    await state.set_state(AddStock.payload)
    await state.update_data(pid=p.id, code=p.code)
    await m.answer('JSONを1行1アカウントで送信:\n{"login_id":"...","password":"...","2fa_secret":"..."}')


@router.message(AddStock.payload)
async def addstock_payload(m: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    ok = ng = 0
    async with SessionLocal() as s:
        for line in m.text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                if not d.get("login_id") or not d.get("password"):
                    raise ValueError
            except Exception:
                ng += 1
                continue
            s.add(Stock(product_id=data["pid"], payload_enc=enc(d)))
            ok += 1
        await s.commit()
        n = await stock_count(s, data["pid"])
    await m.answer(f"追加 {ok}件（失敗 {ng}）\n現在庫 {n}")
    if ok:
        await notify_channel(m.bot, f"入荷 {data['code']} {ok}件 / 在庫 {n}")


@router.message(Command("stock"))
async def stock_list(m: Message):
    if not is_admin(m):
        return
    async with SessionLocal() as s:
        rows = (await s.execute(select(Product.code, Product.name, func.count(Stock.id))
                                .join(Stock, Stock.product_id == Product.id, isouter=True)
                                .where(Stock.status == "available")
                                .group_by(Product.code, Product.name))).all()
    await m.answer("\n".join(f"{c} {n}: {k}" for c, n, k in rows) or "在庫なし")


@router.message(Command("price"))
async def price(m: Message):
    if not is_admin(m):
        return
    a = m.text.split()
    if len(a) < 3:
        await m.answer("/price <code> <yen> [5個] [10個]")
        return
    async with SessionLocal() as s:
        p = await s.scalar(select(Product).where(Product.code == a[1]))
        if p is None:
            await m.answer("コード不正")
            return
        p.price_yen = int(a[2])
        p.price_5 = int(a[3]) if len(a) > 3 else None
        p.price_10 = int(a[4]) if len(a) > 4 else None
        await s.commit()
    await m.answer("更新しました")


@router.message(Command("approve"))
async def approve(m: Message):
    if not is_admin(m):
        return
    oid = int(m.text.split()[1])
    async with SessionLocal() as s:
        o = await s.get(Order, oid)
        if o is None or o.status != "pending":
            await m.answer("対象なし")
            return
        o.status = "paid"
        await s.commit()
    await deliver(m.bot, oid)
    await m.answer(f"#{oid} 納品しました")


@router.message(Command("cancel"))
async def cancel_order(m: Message):
    if not is_admin(m):
        return
    oid = int(m.text.split()[1])
    async with SessionLocal() as s:
        o = await s.get(Order, oid)
        if o and o.status == "pending":
            await release(s, o)
            o.status = "canceled"
            await s.commit()
    await m.answer("キャンセルしました")


@router.message(Command("dead"))
async def dead(m: Message):
    if not is_admin(m):
        return
    async with SessionLocal() as s:
        await s.execute(text("UPDATE stock SET status='dead' WHERE id=:i"), {"i": int(m.text.split()[1])})
        await s.commit()
    await m.answer("死にアカウント登録")


@router.message(Command("give"))
async def give(m: Message):
    if not is_admin(m):
        return
    _, uid, pt, *reason = m.text.split()
    async with SessionLocal() as s:
        await s.execute(text("UPDATE users SET points=points+:p WHERE id=:u"), {"p": int(pt), "u": int(uid)})
        await s.execute(text("INSERT INTO point_ledger (user_id,delta,reason) VALUES (:u,:d,:r)"),
                        {"u": int(uid), "d": int(pt), "r": " ".join(reason) or "manual"})
        await s.commit()
    await m.answer("付与しました")


@router.message(Command("ban"))
async def ban(m: Message):
    if not is_admin(m):
        return
    async with SessionLocal() as s:
        await s.execute(text("UPDATE users SET is_banned = NOT is_banned WHERE id=:u"),
                        {"u": int(m.text.split()[1])})
        await s.commit()
    await m.answer("切替しました")


@router.message(Command("broadcast"))
async def broadcast_start(m: Message, state: FSMContext):
    if not is_admin(m):
        return
    await state.set_state(Broadcast.body)
    await m.answer("配信本文を送信")


@router.message(Broadcast.body)
async def broadcast_send(m: Message, state: FSMContext):
    await state.clear()
    async with SessionLocal() as s:
        ids = (await s.scalars(select(User.id).where(User.is_banned.is_(False)))).all()
    ok = 0
    for uid in ids:
        try:
            await m.bot.send_message(uid, m.html_text)
            ok += 1
        except Exception:
            pass
    await m.answer(f"送信 {ok}/{len(ids)}")