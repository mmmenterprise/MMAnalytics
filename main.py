from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
from typing import Optional
import secrets
from pydantic import BaseModel

from database import get_db, engine, Base, settings
import models
import schemas
import security

# Our own log messages (loggers named "mma.*") go to stderr at INFO level, so they
# show up in Render's logs. Nothing is logged that contains a password or token.
import logging
_mma_log = logging.getLogger("mma")
if not _mma_log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    _mma_log.addHandler(_handler)
    _mma_log.setLevel(logging.INFO)
    _mma_log.propagate = False

# Create tables
Base.metadata.create_all(bind=engine)

def _add_new_columns():
    """create_all() only creates missing tables. When a column is added to a model,
    add it to the existing table too, so schema changes never need a table drop.
    (Only adds nullable columns; never changes or removes anything.)"""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing or not col.nullable or col.primary_key:
                    continue
                col_type = col.type.compile(dialect=engine.dialect)
                conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {col_type}'))
                if col.index:
                    conn.execute(text(f'CREATE INDEX IF NOT EXISTS ix_{table.name}_{col.name} '
                                      f'ON {table.name} ({col.name})'))

_add_new_columns()

app = FastAPI(title="MMA Server", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://mmanalyticsnow.com",
        "https://www.mmanalyticsnow.com",
        "https://mmanalytics-web.onrender.com",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def get_current_user(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
    token = authorization.split(" ", 1)[1]
    token_hash = security.hash_api_key(token)
    user = db.query(models.User).filter(models.User.api_key_hash == token_hash).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid token")
    return user

# ---------------------------------------------------------------------------
# Login (for dashboard)
# ---------------------------------------------------------------------------
import logging as _logging
import smtplib
import ssl
from email.message import EmailMessage
from fastapi import BackgroundTasks, Request

auth_log = _logging.getLogger("mma.auth")
MIN_PASSWORD_LENGTH = 8
PASSWORD_LINK_SENT = ("If that email address has dashboard access, we've sent it a link to set "
                      "your password. The link works for {minutes} minutes.")


def _norm_email(value):
    email = str(value or "").strip().lower()
    return email if "@" in email and "." in email.split("@")[-1] else None


def _new_session(db, dash_user):
    plain = secrets.token_urlsafe(48)
    db.add(models.DashboardSession(
        token_hash=security.hash_api_key(plain),
        dashboard_user_id=dash_user.id,
        expires_at=datetime.utcnow() + timedelta(days=settings.session_days),
    ))
    return plain


def _session_from_header(authorization, db):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Please sign in")
    token_hash = security.hash_api_key(authorization.split(" ", 1)[1])
    row = db.query(models.DashboardSession, models.DashboardUser).join(
        models.DashboardUser, models.DashboardUser.id == models.DashboardSession.dashboard_user_id
    ).filter(models.DashboardSession.token_hash == token_hash).first()
    if not row:
        raise HTTPException(status_code=401, detail="Your session has ended. Please sign in again.")
    session, dash_user = row
    if session.expires_at < datetime.utcnow() or not dash_user.active:
        raise HTTPException(status_code=401, detail="Your session has ended. Please sign in again.")
    return session, dash_user


def get_dashboard_user(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)):
    """Dependency for dashboard endpoints: returns the signed-in person's account."""
    _, dash_user = _session_from_header(authorization, db)
    account = db.query(models.User).filter(models.User.user_id == dash_user.user_id).first()
    if not account:
        raise HTTPException(status_code=401, detail="Account not found")
    return account


def _send_password_email(to_email, link, first_time):
    if not settings.smtp_host or not settings.smtp_user:
        auth_log.error("Password email to %s not sent: SMTP settings are missing", to_email)
        return
    sender = settings.smtp_from or settings.smtp_user
    msg = EmailMessage()
    msg["From"] = f"M&M RPro Analytics <{sender}>"
    msg["To"] = to_email
    msg["Subject"] = ("Set your M&M RPro Analytics password" if first_time
                      else "Reset your M&M RPro Analytics password")
    msg.set_content(
        f"Hello,\n\n"
        f"Someone asked to {'set' if first_time else 'reset'} the password for the "
        f"M&M RPro Analytics dashboard account {to_email}.\n\n"
        f"To choose a password, open this link within {settings.password_reset_minutes} minutes:\n\n"
        f"{link}\n\n"
        f"If you didn't ask for this, you can ignore this email; your password won't change.\n\n"
        f"M&M RPro Analytics\n"
    )
    try:
        ctx = ssl.create_default_context()
        if settings.smtp_port == 465:
            server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=ctx, timeout=30)
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
            server.starttls(context=ctx)
        with server:
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
        auth_log.info("Password email sent to %s", to_email)
    except Exception:
        auth_log.exception("Password email to %s failed", to_email)


class LoginRequest(BaseModel):
    email: str
    password: str


class PasswordLinkRequest(BaseModel):
    email: str


class PasswordSetRequest(BaseModel):
    token: str
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str


def _check_new_password(password):
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise HTTPException(status_code=400,
                            detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")


@app.post("/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    email = _norm_email(payload.email)
    dash_user = db.query(models.DashboardUser).filter(
        models.DashboardUser.email == email, models.DashboardUser.active.is_(True)
    ).first() if email else None
    if not dash_user:
        reason = "unknown or inactive email"
    elif not dash_user.password_hash:
        reason = "no password set yet"
    elif not security.verify_password(payload.password, dash_user.password_hash):
        reason = "wrong password"
    else:
        reason = None
    if reason:
        auth_log.warning("Login failed for %s: %s", email or "(blank email)", reason)
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = _new_session(db, dash_user)
    db.commit()
    auth_log.info("Login: %s (account %s)", dash_user.email, dash_user.user_id)
    return {"status": "ok", "token": token, "email": dash_user.email}


@app.post("/logout")
def logout(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)):
    try:
        session, _ = _session_from_header(authorization, db)
        db.delete(session)
        db.commit()
    except HTTPException:
        pass
    return {"status": "ok"}


@app.post("/password/request")
def password_request(payload: PasswordLinkRequest, background: BackgroundTasks, db: Session = Depends(get_db)):
    """Email a set/reset-password link. Always gives the same answer, so it can't be
    used to find out which emails have accounts."""
    answer = {"status": "ok",
              "message": PASSWORD_LINK_SENT.format(minutes=settings.password_reset_minutes)}
    email = _norm_email(payload.email)
    if not email:
        return answer
    dash_user = db.query(models.DashboardUser).filter(
        models.DashboardUser.email == email, models.DashboardUser.active.is_(True)
    ).first()
    if not dash_user:
        auth_log.warning("Password link requested for unknown or inactive email %s; no email sent", email)
        return answer

    now = datetime.utcnow()
    if dash_user.reset_sent_at and now - dash_user.reset_sent_at < timedelta(seconds=60):
        auth_log.info("Password link for %s not sent: one was sent less than a minute ago", email)
        return answer  # one email a minute per person

    plain = secrets.token_urlsafe(32)
    dash_user.reset_token_hash = security.hash_api_key(plain)
    dash_user.reset_expires_at = now + timedelta(minutes=settings.password_reset_minutes)
    dash_user.reset_sent_at = now
    first_time = dash_user.password_hash is None
    db.commit()

    link = f"{settings.frontend_url.rstrip('/')}/set-password.html?token={plain}"
    auth_log.info("Password link requested for %s (%s)", dash_user.email,
                  "first time" if first_time else "reset")
    background.add_task(_send_password_email, dash_user.email, link, first_time)
    return answer


@app.post("/password/set")
def password_set(payload: PasswordSetRequest, db: Session = Depends(get_db)):
    dash_user = db.query(models.DashboardUser).filter(
        models.DashboardUser.reset_token_hash == security.hash_api_key(payload.token or "")
    ).first()
    if not dash_user or not dash_user.active or not dash_user.reset_expires_at \
            or dash_user.reset_expires_at < datetime.utcnow():
        auth_log.warning("Set password failed: %s",
                         "link not found or already used" if not dash_user
                         else f"link for {dash_user.email} is expired or the user is inactive")
        raise HTTPException(status_code=400,
                            detail="This link is invalid or has expired. Please request a new one.")
    _check_new_password(payload.password)

    dash_user.password_hash = security.hash_password(payload.password)
    dash_user.password_set_at = datetime.utcnow()
    dash_user.reset_token_hash = None
    dash_user.reset_expires_at = None
    # Sign out everywhere else, then sign in here.
    db.query(models.DashboardSession).filter(
        models.DashboardSession.dashboard_user_id == dash_user.id).delete()
    token = _new_session(db, dash_user)
    db.commit()
    auth_log.info("Password set for %s", dash_user.email)
    return {"status": "ok", "token": token, "email": dash_user.email}


@app.post("/password/change")
def password_change(payload: PasswordChangeRequest, authorization: Optional[str] = Header(None),
                    db: Session = Depends(get_db)):
    session, dash_user = _session_from_header(authorization, db)
    if not dash_user.password_hash or \
            not security.verify_password(payload.current_password, dash_user.password_hash):
        auth_log.warning("Password change failed for %s: current password incorrect", dash_user.email)
        raise HTTPException(status_code=400, detail="Your current password is incorrect.")
    _check_new_password(payload.new_password)

    dash_user.password_hash = security.hash_password(payload.new_password)
    dash_user.password_set_at = datetime.utcnow()
    # Keep this browser signed in; sign out all others.
    db.query(models.DashboardSession).filter(
        models.DashboardSession.dashboard_user_id == dash_user.id,
        models.DashboardSession.id != session.id).delete()
    db.commit()
    auth_log.info("Password changed for %s", dash_user.email)
    return {"status": "ok"}

# ---------------------------------------------------------------------------
# Dashboard endpoints
# ---------------------------------------------------------------------------
def _store_sid(store):
    """The store drop-down sends a store SID, or "all"."""
    store = (store or "").strip()
    return None if store.lower() in ("", "all") else store

def _period_cutoff(period: str):
    now = datetime.utcnow()
    if period == "30d":
        return now - timedelta(days=30)
    if period == "mtd":
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if period == "ytd":
        return now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return now - timedelta(days=7)  # default 7d

def _period_days(cutoff):
    """Days in the period so far (at least 1), for average sales per day."""
    return max((datetime.utcnow() - cutoff).total_seconds() / 86400, 1.0)

def _is_stockout(on_hand, sold_qty, days):
    """Stockout risk: the item sold in the period and on hand is less than its
    average sales per day for the period."""
    return sold_qty > 0 and on_hand * days < sold_qty

EXCESS_DAYS = 90  # more stock on hand than this many days of average sales is excess

def _is_excess(on_hand, sold_qty, days):
    """Excess: on hand would last more than EXCESS_DAYS at the period's average
    sales per day. Stock that did not sell at all in the period is excess."""
    return on_hand > 0 and on_hand * days > EXCESS_DAYS * sold_qty

def _risk_query(kind, cutoff, store_sid, user, db):
    """Item/store pairs at risk, as a query of (item_sid, storesid, on_hand, sold).

    stockout: sold in the period and on hand < one day's average sales.
    excess:   on hand > EXCESS_DAYS of average sales (in stock, no sales = excess).
    """
    from sqlalchemy import func
    L, S, I = models.SalesLine, models.SalesDocument, models.Inventory
    sold_q = db.query(
        L.invn_sbs_item_sid.label("item_sid"), S.storesid.label("storesid"),
        func.sum(L.quantity).label("sold"),
    ).join(S, (S.user_id == L.user_id) & (S.sid == L.document_sid)).filter(
        L.user_id == user.user_id, S.created_datetime >= cutoff, L.invn_sbs_item_sid.isnot(None))
    inv_q = db.query(
        I.sid.label("item_sid"), I.qtystoresid.label("storesid"), func.sum(I.qtyqty).label("on_hand"),
    ).filter(I.user_id == user.user_id)
    if store_sid:
        sold_q = sold_q.filter(S.storesid == store_sid)
        inv_q = inv_q.filter(I.qtystoresid == store_sid)
    sold_sq = sold_q.group_by(L.invn_sbs_item_sid, S.storesid).subquery()
    inv_sq = inv_q.group_by(I.sid, I.qtystoresid).subquery()
    days = _period_days(cutoff)

    if kind == "stockout":
        on_hand = func.coalesce(inv_sq.c.on_hand, 0)
        return db.query(sold_sq.c.item_sid, sold_sq.c.storesid, on_hand.label("on_hand"),
                        sold_sq.c.sold.label("sold")).select_from(sold_sq).outerjoin(
            inv_sq, (inv_sq.c.item_sid == sold_sq.c.item_sid) & (inv_sq.c.storesid == sold_sq.c.storesid)
        ).filter(sold_sq.c.sold > 0, on_hand * days < sold_sq.c.sold)

    sold = func.coalesce(sold_sq.c.sold, 0)
    return db.query(inv_sq.c.item_sid, inv_sq.c.storesid, inv_sq.c.on_hand.label("on_hand"),
                    sold.label("sold")).select_from(inv_sq).outerjoin(
        sold_sq, (sold_sq.c.item_sid == inv_sq.c.item_sid) & (sold_sq.c.storesid == inv_sq.c.storesid)
    ).filter(inv_sq.c.on_hand > 0, inv_sq.c.on_hand * days > EXCESS_DAYS * sold)

RISK_ROWS = 500  # most rows shown in the Stockout Risks / Excess Inventory lists

def _risk_items(kind, cutoff, store_sid, user, db):
    """The stockout or excess list: most urgent first (stockout: fastest sellers;
    excess: most money tied up), with item details."""
    from sqlalchemy import func
    q = _risk_query(kind, cutoff, store_sid, user, db).subquery()
    Item = models.Item
    value = q.c.on_hand * func.coalesce(Item.cost, 0)
    order = q.c.sold.desc() if kind == "stockout" else value.desc()
    rows = db.query(q.c.item_sid, q.c.storesid, q.c.on_hand, q.c.sold,
                    Item.description1, Item.upc, Item.alu, Item.cost).outerjoin(
        Item, (Item.user_id == user.user_id) & (Item.sid == q.c.item_sid)
    ).order_by(order, q.c.item_sid).limit(RISK_ROWS).all()
    store_names = _store_names(user, db)
    days = _period_days(cutoff)
    out = []
    for item_sid, storesid, on_hand, sold, desc, upc, alu, cost in rows:
        on_hand, sold = float(on_hand or 0), float(sold or 0)
        out.append({
            "sid": item_sid,
            "description": desc or item_sid,
            "upc_alu": upc or alu or "",
            "store_name": store_names.get(storesid) or storesid,
            "cost": f"${float(cost):,.2f}" if cost is not None else "",
            "on_hand": round(on_hand, 1),
            "sold_qty": round(sold, 1),
            "per_day": round(sold / days, 2),
        })
    return out

def _store_names(user, db):
    return {sid: name for sid, name in db.query(models.Store.storesid, models.Store.storename)
            .filter(models.Store.user_id == user.user_id)}

GMROI_DAYS = 365  # GMROI is always measured over the last year, whatever the period

def _gmroi_margins(user, db, store_sid=None, item_sids=None):
    """Gross margin (sales - cost of sales, before tax) over the last GMROI_DAYS,
    per (item sid, store sid)."""
    from sqlalchemy import func
    L, S = models.SalesLine, models.SalesDocument
    q = db.query(
        L.invn_sbs_item_sid, S.storesid,
        func.coalesce(func.sum(L.quantity * L.price), 0) - func.coalesce(func.sum(L.quantity * L.cost), 0),
    ).join(S, (S.user_id == L.user_id) & (S.sid == L.document_sid)).filter(
        L.user_id == user.user_id,
        S.created_datetime >= datetime.utcnow() - timedelta(days=GMROI_DAYS),
    )
    if store_sid:
        q = q.filter(S.storesid == store_sid)
    if item_sids is not None:
        q = q.filter(L.invn_sbs_item_sid.in_(item_sids))
    return {(i, st): float(m or 0) for i, st, m in q.group_by(L.invn_sbs_item_sid, S.storesid)}

@app.get("/dashboard/stores")
def dashboard_stores(user: models.User = Depends(get_dashboard_user), db: Session = Depends(get_db)):
    stores = db.query(models.Store.storecode, models.Store.storename, models.Store.storesid).filter(
        models.Store.user_id == user.user_id
    ).all()
    return [{"storecode": s[0], "storename": s[1], "storesid": s[2]} for s in stores]

@app.get("/dashboard/summary")
def dashboard_summary(
    period: str = "7d",
    store: str = "all",
    user: models.User = Depends(get_dashboard_user),
    db: Session = Depends(get_db)
):
    from sqlalchemy import func
    cutoff = _period_cutoff(period)
    store_sid = _store_sid(store)

    def sales_store(q):
        return q.filter(models.SalesDocument.storesid == store_sid) if store_sid else q

    def inv_store(q):
        return q.filter(models.Inventory.qtystoresid == store_sid) if store_sid else q

    # Sales aggregates for the period (including COGS from lines)
    sales_q = sales_store(db.query(
        func.coalesce(func.sum(models.SalesDocument.sold_qty), 0),
        func.coalesce(func.sum(models.SalesDocument.transaction_subtotal), 0)
    ).filter(
        models.SalesDocument.user_id == user.user_id,
        models.SalesDocument.created_datetime >= cutoff
    )).first()

    sold_qty = float(sales_q[0] or 0)
    sold_p = float(sales_q[1] or 0)

    # Inventory totals (current on-hand)
    inv_q = inv_store(db.query(
        func.coalesce(func.sum(models.Inventory.qtyqty), 0)
    ).filter(models.Inventory.user_id == user.user_id)).scalar() or 0
    on_hand_qty = float(inv_q)

    # GMROI: last year's gross margin / current inventory at cost
    margin_12m = sum(_gmroi_margins(user, db, store_sid).values())
    inv_cost = float(inv_store(db.query(
        func.coalesce(func.sum(models.Inventory.qtyqty * models.Item.cost), 0)
    ).join(
        models.Item,
        (models.Item.user_id == models.Inventory.user_id) &
        (models.Item.sid == models.Inventory.sid)
    ).filter(models.Inventory.user_id == user.user_id, models.Inventory.qtyqty > 0)).scalar() or 0)
    gmroi = (margin_12m / inv_cost) if inv_cost > 0 else 0

    # Metrics
    turn = (sold_qty / on_hand_qty) if on_hand_qty else 0
    stock_sales = (on_hand_qty / sold_qty) if sold_qty else 0
    sell_thru = (sold_qty / (sold_qty + on_hand_qty) * 100) if (sold_qty + on_hand_qty) else 0

    # Stockout risks and excess: same rules (and same queries) as the item lists.
    stockout_risks = _risk_query("stockout", cutoff, store_sid, user, db).count()
    excess_inventory = _risk_query("excess", cutoff, store_sid, user, db).count()

    return {
        "period": period,
        "sold_qty": round(sold_qty, 1),
        "sold_p": f"${sold_p:,.2f}",
        "turn": round(turn, 2),
        "gmroi": round(gmroi, 2),
        "stock_sales": round(stock_sales, 2),
        "sell_thru": f"{sell_thru:.1f}%",
        "stockout_risks": int(stockout_risks),
        "excess_inventory": int(excess_inventory)
    }

@app.get("/dashboard/sales-chart")
def dashboard_sales_chart(
    period: str = "30d",
    metric: str = "sold_p",
    include_last_year: bool = False,
    store: str = "all",
    user: models.User = Depends(get_dashboard_user),
    db: Session = Depends(get_db)
):
    from sqlalchemy import func
    cutoff = _period_cutoff(period)

    store_sid = _store_sid(store)
    try:
        if metric in SALES_CHART_METRICS:
            now = datetime.utcnow()
            result = {"metric": metric,
                      "current": _sales_chart_points(metric, cutoff, now, user, db, store_sid)}
            if include_last_year:
                # Same days 52 weeks earlier, so weekdays line up; plotted on this year's dates.
                shift = timedelta(weeks=52)
                points = _sales_chart_points(metric, cutoff - shift, now - shift, user, db, store_sid)
                result["last_year"] = [{"date": cur["date"], "ly_date": p["date"], "value": p["value"]}
                                       for cur, p in zip(result["current"], points)]
            return result

        # Inventory-based metrics (no last-year comparison)
        return _calc_inventory_metrics(metric, cutoff, user, db, store_sid)
    except Exception as e:
        return {"metric": metric, "current": [], "error": str(e)}

SALES_CHART_METRICS = ("sold_qty", "sold_p", "margin")

def _sales_chart_points(metric, start, end, user, db, store_sid):
    """One point per calendar day from start to end (days without sales are 0)."""
    from sqlalchemy import func
    day = func.date(models.SalesDocument.created_datetime)

    def in_range(q):
        q = q.filter(models.SalesDocument.user_id == user.user_id,
                     models.SalesDocument.created_datetime >= start,
                     models.SalesDocument.created_datetime < end)
        return q.filter(models.SalesDocument.storesid == store_sid) if store_sid else q

    totals = {str(d): (float(qty or 0), float(amt or 0)) for d, qty, amt in in_range(db.query(
        day, func.sum(models.SalesDocument.sold_qty), func.sum(models.SalesDocument.transaction_subtotal)
    )).group_by(day)}
    cogs = {}
    if metric == "margin":
        cogs = {str(d): float(c or 0) for d, c in in_range(db.query(
            day, func.sum(models.SalesLine.quantity * models.SalesLine.cost)
        ).select_from(models.SalesLine).join(
            models.SalesDocument,
            (models.SalesDocument.user_id == models.SalesLine.user_id) &
            (models.SalesDocument.sid == models.SalesLine.document_sid)
        ).filter(models.SalesLine.user_id == user.user_id)).group_by(day)}

    points = []
    d = start.date()
    while d <= end.date():
        key = d.isoformat()
        qty, amt = totals.get(key, (0.0, 0.0))
        value = qty if metric == "sold_qty" else amt if metric == "sold_p" else amt - cogs.get(key, 0.0)
        points.append({"date": key, "value": round(value, 2)})
        d += timedelta(days=1)
    return points

def _calc_inventory_metrics(metric, cutoff, user, db, store_sid=None):
    from sqlalchemy import func

    def by_store(q, col):
        return q.filter(col == store_sid) if store_sid else q

    current_oh = by_store(db.query(func.coalesce(func.sum(models.Inventory.qtyqty), 0)).filter(
        models.Inventory.user_id == user.user_id
    ), models.Inventory.qtystoresid).scalar() or 0
    current_oh = float(current_oh)

    # Get daily sales with cost for GM
    daily_sales = by_store(db.query(
        func.date(models.SalesDocument.created_datetime).label("day"),
        func.coalesce(func.sum(models.SalesDocument.sold_qty), 0),
        func.coalesce(func.sum(models.SalesDocument.transaction_subtotal), 0)
    ).filter(
        models.SalesDocument.user_id == user.user_id,
        models.SalesDocument.created_datetime >= cutoff
    ), models.SalesDocument.storesid).group_by(func.date(models.SalesDocument.created_datetime)).all()
    sales_by_day = {str(r[0]): {"qty": float(r[1]), "amt": float(r[2])} for r in daily_sales}

    # Daily COGS from sales lines
    daily_cogs = by_store(db.query(
        func.date(models.SalesDocument.created_datetime).label("day"),
        func.coalesce(func.sum(models.SalesLine.quantity * models.SalesLine.cost), 0)
    ).select_from(models.SalesLine).join(
        models.SalesDocument,
        (models.SalesDocument.user_id == models.SalesLine.user_id) &
        (models.SalesDocument.sid == models.SalesLine.document_sid)
    ).filter(
        models.SalesLine.user_id == user.user_id,
        models.SalesDocument.created_datetime >= cutoff
    ), models.SalesDocument.storesid).group_by(func.date(models.SalesDocument.created_datetime)).all()
    cogs_by_day = {str(r[0]): float(r[1]) for r in daily_cogs}

    # Average item cost for inventory valuation
    avg_cost = db.query(func.avg(models.Item.cost)).filter(
        models.Item.user_id == user.user_id,
        models.Item.cost.isnot(None),
        models.Item.cost > 0
    ).scalar() or 1
    avg_cost = float(avg_cost)

    # Get daily receiving
    daily_recv = db.query(
        func.date(models.Receiving.recvdate).label("day"),
        func.coalesce(func.sum(models.Receiving.qty), 0)
    ).filter(
        models.Receiving.user_id == user.user_id,
        models.Receiving.recvdate >= cutoff
    ).filter(*([models.Receiving.storesid == store_sid] if store_sid else [])).group_by(func.date(models.Receiving.recvdate)).all()
    recv_by_day = {str(r[0]): float(r[1]) for r in daily_recv}

    # Get daily transfers out
    daily_trans = db.query(
        func.date(models.Transfer.transdate).label("day"),
        func.coalesce(func.sum(models.Transfer.qty), 0)
    ).filter(
        models.Transfer.user_id == user.user_id,
        models.Transfer.transdate >= cutoff
    ).filter(*([models.Transfer.storesid == store_sid] if store_sid else [])).group_by(func.date(models.Transfer.transdate)).all()
    trans_by_day = {str(r[0]): float(r[1]) for r in daily_trans}

    # Get daily adjustments
    daily_adj = db.query(
        func.date(models.Adjustment.adjdate).label("day"),
        func.coalesce(func.sum(models.Adjustment.deltaqty), 0)
    ).filter(
        models.Adjustment.user_id == user.user_id,
        models.Adjustment.adjdate >= cutoff
    ).filter(*([models.Adjustment.storesid == store_sid] if store_sid else [])).group_by(func.date(models.Adjustment.adjdate)).all()
    adj_by_day = {str(r[0]): float(r[1]) for r in daily_adj}

    # Build daily on-hand by working backward from current
    # Collect all dates
    all_dates = set(sales_by_day.keys()) | set(recv_by_day.keys()) | set(trans_by_day.keys()) | set(adj_by_day.keys())
    all_dates = sorted(all_dates)

    # Work backward: start from today, reverse movements
    oh = current_oh
    daily_oh = {}
    for d in reversed(all_dates):
        daily_oh[d] = oh
        # Reverse the day's movements to get prior day's on-hand
        sold_qty = sales_by_day.get(d, {}).get("qty", 0)
        oh = oh + sold_qty - recv_by_day.get(d, 0) + trans_by_day.get(d, 0) - adj_by_day.get(d, 0)

    # Calculate the requested metric per day
    points = []
    for d in all_dates:
        s = sales_by_day.get(d, {"qty": 0, "amt": 0})
        sold_qty = s["qty"]
        sold_amt = s["amt"]
        cogs = cogs_by_day.get(d, 0)
        onhand = daily_oh.get(d, current_oh)
        gm = sold_amt - cogs
        inv_cost = onhand * avg_cost

        if metric == "turn":
            val = (sold_qty / onhand) if onhand else 0
        elif metric == "stock_sales":
            val = (onhand / sold_qty) if sold_qty else 0
        elif metric == "sell_thru":
            val = (sold_qty / (sold_qty + onhand) * 100) if (sold_qty + onhand) else 0
        elif metric == "margin":
            val = gm  # Sold P$ - COGS
        else:
            val = sold_qty
        points.append({"date": d, "value": round(val, 4)})

    return {"metric": metric, "current": points}

ITEM_ROWS = 100  # rows in the Item Performance table

@app.get("/dashboard/items")
def dashboard_items(
    period: str = "7d",
    store: str = "all",
    view: str = "performance",
    user: models.User = Depends(get_dashboard_user),
    db: Session = Depends(get_db)
):
    from sqlalchemy import func
    cutoff = _period_cutoff(period)
    store_sid = _store_sid(store)
    if view in ("stockout", "excess"):
        return _risk_items(view, cutoff, store_sid, user, db)

    # 1. The top sellers for the period: per item and store, with actual cost.
    sold_qty_col = func.coalesce(func.sum(models.SalesLine.quantity), 0)
    sales_q = db.query(
        models.SalesLine.invn_sbs_item_sid,
        models.SalesDocument.storesid,
        sold_qty_col.label("sold_qty"),
        func.coalesce(func.sum(models.SalesLine.quantity * models.SalesLine.price), 0).label("sold_p"),
        func.coalesce(func.sum(models.SalesLine.quantity * models.SalesLine.cost), 0).label("cogs")
    ).join(
        models.SalesDocument,
        (models.SalesDocument.user_id == models.SalesLine.user_id) &
        (models.SalesDocument.sid == models.SalesLine.document_sid)
    ).filter(
        models.SalesLine.user_id == user.user_id,
        models.SalesDocument.created_datetime >= cutoff,
        models.SalesLine.invn_sbs_item_sid.isnot(None),
    )
    if store_sid:
        sales_q = sales_q.filter(models.SalesDocument.storesid == store_sid)
    top_sales = sales_q.group_by(
        models.SalesLine.invn_sbs_item_sid, models.SalesDocument.storesid
    ).order_by(sold_qty_col.desc()).limit(ITEM_ROWS).all()

    rows = {}  # (item sid, store sid) -> figures, in display order
    for item_sid, storesid, sold_qty, sold_p, cogs in top_sales:
        rows[(item_sid, storesid)] = {"sold_qty": float(sold_qty or 0), "sold_p": float(sold_p or 0),
                                      "cogs": float(cogs or 0), "on_hand": 0.0}

    # 2. On hand for those items and stores.
    inv_qty = func.sum(models.Inventory.qtyqty)
    if rows:
        for item_sid, storesid, qty in db.query(
                models.Inventory.sid, models.Inventory.qtystoresid, inv_qty
        ).filter(
            models.Inventory.user_id == user.user_id,
            models.Inventory.sid.in_({k[0] for k in rows}),
            models.Inventory.qtystoresid.in_({k[1] for k in rows if k[1]}),
        ).group_by(models.Inventory.sid, models.Inventory.qtystoresid):
            if (item_sid, storesid) in rows:
                rows[(item_sid, storesid)]["on_hand"] = float(qty or 0)

    # 3. Fewer than ITEM_ROWS sellers: fill up with the items holding the most stock
    #    that did not sell in the period (slow movers / excess).
    if len(rows) < ITEM_ROWS:
        filler = db.query(models.Inventory.sid, models.Inventory.qtystoresid, inv_qty.label("on_hand")).filter(
            models.Inventory.user_id == user.user_id,
            *([models.Inventory.qtystoresid == store_sid] if store_sid else [])
        ).group_by(models.Inventory.sid, models.Inventory.qtystoresid).having(inv_qty > 0) \
         .order_by(inv_qty.desc()).limit(ITEM_ROWS + len(rows))
        for item_sid, storesid, qty in filler:
            if len(rows) >= ITEM_ROWS:
                break
            if (item_sid, storesid) not in rows:
                rows[(item_sid, storesid)] = {"sold_qty": 0.0, "sold_p": 0.0, "cogs": 0.0,
                                              "on_hand": float(qty or 0)}

    # 4. Item descriptions/costs and store names.
    items = {}
    if rows:
        items = {sid: (desc, cost, upc or alu or "") for sid, desc, cost, upc, alu in db.query(
            models.Item.sid, models.Item.description1, models.Item.cost, models.Item.upc, models.Item.alu
        ).filter(models.Item.user_id == user.user_id, models.Item.sid.in_({k[0] for k in rows}))}
    store_names = _store_names(user, db)

    days = _period_days(cutoff)
    margins = _gmroi_margins(user, db, store_sid, {k[0] for k in rows}) if rows else {}
    results = []
    for (sid, storesid), r in rows.items():
        desc, cost, upc_alu = items.get(sid, (None, None, ""))
        sold_qty, sold_p, cogs, on_hand = r["sold_qty"], r["sold_p"], r["cogs"], r["on_hand"]
        turn = (sold_qty / on_hand) if on_hand else 0
        inv_cost = on_hand * float(cost or 0)
        gmroi = (margins.get((sid, storesid), 0) / inv_cost) if inv_cost > 0 else 0
        stock_sales = (on_hand / sold_qty) if sold_qty else 0
        sell_thru = (sold_qty / (sold_qty + on_hand) * 100) if (sold_qty + on_hand) else 0
        stockout = _is_stockout(on_hand, sold_qty, days)
        excess = _is_excess(on_hand, sold_qty, days)

        results.append({
            "sid": sid,
            "description": desc or sid,
            "upc_alu": upc_alu,
            "store_name": store_names.get(storesid) or storesid,
            "sold_qty": round(sold_qty, 1),
            "sold_p": f"${sold_p:,.2f}",
            "turn": round(turn, 2),
            "gmroi": round(gmroi, 2),
            "stock_sales": round(stock_sales, 2),
            "sell_thru": f"{sell_thru:.1f}%",
            "stockout": "Yes" if stockout else "No",
            "excess": "Yes" if excess else "No"
        })
    return results

@app.get("/dashboard/recommendations")
def dashboard_recommendations(user: models.User = Depends(get_dashboard_user), db: Session = Depends(get_db)):
    from sqlalchemy import func

    # Low on-hand items (qty <= 5), with item description and store name
    rows = db.query(
        models.Inventory.sid,
        models.Inventory.qtystoresid,
        models.Inventory.qtyqty,
        models.Item.description1,
        models.Store.storename
    ).outerjoin(
        models.Item,
        (models.Item.user_id == models.Inventory.user_id) &
        (models.Item.sid == models.Inventory.sid)
    ).outerjoin(
        models.Store,
        (models.Store.user_id == models.Inventory.user_id) &
        (models.Store.storesid == models.Inventory.qtystoresid)
    ).filter(
        models.Inventory.user_id == user.user_id,
        models.Inventory.qtyqty <= 5
    ).order_by(models.Inventory.qtyqty).limit(50).all()

    results = []
    for sid, storesid, on_hand, desc, store_name in rows:
        on_order = db.query(func.coalesce(func.sum(models.OpenPO.qty_on_order), 0)).filter(
            models.OpenPO.user_id == user.user_id,
            models.OpenPO.sid == sid,
            models.OpenPO.storesid == storesid
        ).scalar() or 0

        results.append({
            "sid": sid,
            "description": desc or sid,
            "storesid": storesid,
            "store_name": store_name or storesid,
            "on_hand": float(on_hand or 0),
            "on_order": float(on_order)
        })

    return results

# ---------------------------------------------------------------------------
# Ask AI
# ---------------------------------------------------------------------------
import json
import logging
from decimal import Decimal
from typing import List

import anthropic

logger = logging.getLogger("mma.ask")

# Used when the user has no model configured, or their configured model has
# been retired. (The old default, claude-sonnet-4-20250514, was retired in
# June 2026, so every request that relied on it failed.)
ASK_DEFAULT_MODEL = "claude-opus-5-5"
ASK_MAX_TOOL_ROUNDS = 8
ASK_MAX_HISTORY_TURNS = 10

QUERY_TOOL = {
    "name": "query_data",
    "description": (
        "Query this retailer's Retail Pro data. Every query is already limited to the "
        "current user's data. Prefer aggregated queries (group_by 'total', 'date', "
        "'item' or 'store') over raw rows: raw rows are capped at 100, so never add up "
        "raw rows to get a total.\n\n"
        "Tables and useful columns:\n"
        "- sales_documents: one row per receipt. created_datetime, sold_qty, return_qty, "
        "transaction_subtotal (sales amount before tax; 'amount' in aggregates), "
        "transaction_total_amt (including tax), storesid (store SID), store_number, "
        "document_number. group_by: total | date | store.\n"
        "- sales_lines: one row per item sold on a receipt (dates come from the receipt). "
        "invn_sbs_item_sid, quantity, price, cost. Sales amount = quantity * price. "
        "group_by: total | date | store | item (ranked by qty, or by amount with order_by='amount').\n"
        "- inventory: current on-hand quantity. sid (item), qtystoresid (store SID), qtyqty. "
        "group_by: total | item | store.\n"
        "- items: item master. sid, sku, upc, alu, description1, description2, vendorcode, "
        "dcscode, cost, price, lastsolddate, lastrcvddate.\n"
        "- stores: storesid, storeno, storecode, storename.\n"
        "- receiving: stock coming into a store, including stock transferred in from "
        "another store. doc_sid (receiving document), itemsid, storesid (receiving store), "
        "qty, cost, recvdate.\n"
        "- transfers: stock sent out of a store to another store. doc_sid (transfer "
        "document), itemsid, storesid (the store sending the stock), qty, cost, transdate. "
        "The incoming side of a transfer is recorded in receiving, not here.\n"
        "- adjustments: doc_sid, itemsid, storesid, deltaqty (+/- change), cost, adjdate.\n"
        "- open_pos: sid (item), storesid, qty_on_order, po_number."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "table": {
                "type": "string",
                "enum": ["sales_documents", "sales_lines", "inventory", "items", "stores",
                         "receiving", "transfers", "adjustments", "open_pos"],
            },
            "group_by": {
                "type": "string",
                "enum": ["none", "total", "date", "item", "store"],
                "description": "How to aggregate. 'none' returns raw rows.",
            },
            "filters": {
                "type": "object",
                "description": "All optional.",
                "properties": {
                    "start_date": {"type": "string", "description": "YYYY-MM-DD, inclusive"},
                    "end_date": {"type": "string", "description": "YYYY-MM-DD, inclusive"},
                    "storesid": {"type": "string", "description": "Store SID (all tables that have a store)"},
                    "item_sid": {"type": "string", "description": "Item SID"},
                    "search": {"type": "string", "description": "items only: text to match in description, SKU, UPC or ALU"},
                },
            },
            "order_by": {
                "type": "string",
                "enum": ["qty", "amount"],
                "description": "Ranking for group_by='item' (default qty).",
            },
            "limit": {"type": "integer", "description": "Max rows, 1-100 (default 50)."},
        },
        "required": ["table"],
    },
}


class AskTurn(BaseModel):
    role: str
    content: str


class AskRequest(BaseModel):
    question: str
    history: List[AskTurn] = []


def _jsonable(obj):
    if isinstance(obj, list):
        return [_jsonable(i) for i in obj]
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        return float(obj)
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return obj


def _ask_system_prompt(user, db):
    stores = db.query(models.Store.storesid, models.Store.storeno,
                      models.Store.storecode, models.Store.storename).filter(
        models.Store.user_id == user.user_id
    ).limit(50).all()
    store_lines = "\n".join(
        f"- storesid={s[0]}, storeno={s[1]}, code={s[2]}, name={s[3]}" for s in stores
    ) or "- (no stores uploaded)"
    today = datetime.utcnow().date().isoformat()
    return (
        "You are the analytics assistant in M&M RPro Analytics, a dashboard for a retailer "
        "that uses Retail Pro. Answer the user's questions about their sales, inventory, "
        "receiving, transfers, adjustments and purchase orders. Use the query_data tool to "
        "look up the numbers; never invent figures. If the data can't answer the question, "
        "say so plainly.\n\n"
        "Keep answers short and concrete: lead with the answer, then the key numbers. Format "
        "money as $1,234.56. The answer is shown as plain text in a narrow chat panel, so "
        "don't use markdown headings or tables; short lists starting with '-' are fine.\n\n"
        f"Today's date is {today} (UTC). Interpret relative dates like 'last week' or "
        "'this month' from it, and state the date range you used.\n\n"
        f"The user's stores:\n{store_lines}"
    )


def _history_messages(history):
    """Turn the chat history from the browser into alternating user/assistant messages."""
    msgs = []
    for turn in history[-ASK_MAX_HISTORY_TURNS * 2:]:
        if turn.role not in ("user", "assistant") or not turn.content.strip():
            continue
        if msgs and msgs[-1]["role"] == turn.role:
            msgs[-1]["content"] += "\n\n" + turn.content
        else:
            msgs.append({"role": turn.role, "content": turn.content})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    # The new question is appended as a user turn, so history must end on assistant.
    if msgs and msgs[-1]["role"] == "user":
        msgs.pop()
    return msgs


def _call_claude(client, model, system, messages):
    kwargs = dict(model=model, max_tokens=16000, system=system,
                  tools=[QUERY_TOOL], messages=messages)
    if model == ASK_DEFAULT_MODEL:
        kwargs.update(
            output_config={"effort": "medium"},
            # If a safety classifier declines, the API retries on a fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    return client.beta.messages.create(**kwargs)


@app.post("/ask")
def ask_ai(payload: AskRequest, user: models.User = Depends(get_dashboard_user), db: Session = Depends(get_db)):
    question = payload.question.strip()
    if not question:
        return {"answer": "Please type a question."}
    if not user.claude_key_encrypted:
        return {"answer": "No Claude API key is configured for your account. Add one in the "
                          "M&M RPro Analytics settings in Retail Pro and upload again."}

    try:
        claude_key = security.decrypt_claude_key(user.claude_key_encrypted)
    except Exception:
        logger.exception("Could not decrypt Claude key for user %s", user.user_id)
        return {"answer": "Your stored Claude API key could not be read (the server's "
                          "ENCRYPTION_KEY may have changed). Please re-enter your key and upload again."}

    client = anthropic.Anthropic(api_key=claude_key, timeout=120.0, max_retries=2)
    model = (user.claude_model or "").strip() or ASK_DEFAULT_MODEL
    system = _ask_system_prompt(user, db)
    messages = _history_messages(payload.history)
    messages.append({"role": "user", "content": question})

    try:
        for _ in range(ASK_MAX_TOOL_ROUNDS):
            try:
                response = _call_claude(client, model, system, messages)
            except anthropic.NotFoundError:
                if model == ASK_DEFAULT_MODEL:
                    raise
                # The configured model is retired or unknown: use the default instead.
                logger.warning("Model %r not found for user %s; using %s",
                               model, user.user_id, ASK_DEFAULT_MODEL)
                model = ASK_DEFAULT_MODEL
                response = _call_claude(client, model, system, messages)

            if response.stop_reason == "refusal":
                return {"answer": "Claude declined to answer that question."}

            if response.stop_reason != "tool_use":
                text = "\n\n".join(b.text for b in response.content
                                   if b.type == "text" and b.text.strip())
                return {"answer": text.strip() or "Claude returned an empty answer. Please try rephrasing."}

            # Run every tool call in this turn and return all results in one message.
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                try:
                    result = _execute_tool(block.name, block.input or {}, user, db)
                    is_error = isinstance(result, dict) and "error" in result
                except Exception as e:
                    db.rollback()
                    logger.exception("query_data failed: %s", block.input)
                    result, is_error = {"error": f"Query failed: {e}"}, True
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(_jsonable(result)),
                    "is_error": is_error,
                })
            messages.append({"role": "user", "content": results})

        return {"answer": "That question needed too many lookups. Please try a narrower question."}

    except anthropic.AuthenticationError:
        return {"answer": "Your Claude API key was rejected. Please check the key in your settings."}
    except anthropic.PermissionDeniedError as e:
        return {"answer": f"Your Claude API key can't use this model: {e.message}"}
    except anthropic.NotFoundError as e:
        return {"answer": f"Claude model not available: {e.message}"}
    except anthropic.RateLimitError:
        return {"answer": "Claude is rate-limiting this API key right now. Please try again in a minute."}
    except anthropic.BadRequestError as e:
        logger.error("Claude rejected the request: %s", e.message)
        return {"answer": f"Claude rejected the request: {e.message}"}
    except anthropic.APIStatusError as e:
        logger.error("Claude API error %s: %s", e.status_code, e.message)
        return {"answer": f"Claude API error ({e.status_code}). Please try again."}
    except anthropic.APIConnectionError:
        return {"answer": "Couldn't reach the Claude API. Please try again."}
    except Exception as e:
        logger.exception("Ask AI failed")
        return {"answer": f"Error: {e}"}


def _parse_day(value):
    """Parse 'YYYY-MM-DD' (or an ISO datetime) to a datetime; None if missing/invalid."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).strip()[:19])
    except ValueError:
        return None


def _date_filters(q, date_col, filters):
    start = _parse_day(filters.get("start_date"))
    end = _parse_day(filters.get("end_date"))
    if start:
        q = q.filter(date_col >= start)
    if end:
        if end.hour == end.minute == end.second == 0:
            q = q.filter(date_col < end + timedelta(days=1))  # include the whole end day
        else:
            q = q.filter(date_col <= end)
    return q


def _execute_tool(name, inputs, user, db):
    from sqlalchemy import func, or_
    if name != "query_data":
        return {"error": f"Unknown tool: {name}"}

    table = str(inputs.get("table") or "").lower()
    filters = inputs.get("filters") or {}
    if not isinstance(filters, dict):
        filters = {}
    group_by = (inputs.get("group_by") or "none").lower()
    order_by = (inputs.get("order_by") or "qty").lower()
    try:
        limit = max(1, min(int(inputs.get("limit") or 50), 100))
    except (TypeError, ValueError):
        limit = 50

    uid = user.user_id
    S, L, I, Inv = models.SalesDocument, models.SalesLine, models.Item, models.Inventory

    # ---- sales_documents ---------------------------------------------------
    if table == "sales_documents":
        def base(*cols):
            q = db.query(*cols).filter(S.user_id == uid)
            q = _date_filters(q, S.created_datetime, filters)
            if filters.get("storesid"):
                q = q.filter(S.storesid == str(filters["storesid"]))
            return q

        sums = (func.count(S.id).label("receipts"),
                func.coalesce(func.sum(S.sold_qty), 0).label("qty"),
                func.coalesce(func.sum(S.transaction_subtotal), 0).label("amount"))
        if group_by == "total":
            r = base(*sums).first()
            return {"receipts": r[0], "qty": float(r[1]), "amount": float(r[2])}
        if group_by == "date":
            day = func.date(S.created_datetime)
            rows = base(day, *sums).group_by(day).order_by(day.desc()).limit(limit).all()
            return [{"date": str(r[0]), "receipts": r[1], "qty": float(r[2]), "amount": float(r[3])}
                    for r in sorted(rows, key=lambda r: str(r[0]))]
        if group_by == "store":
            rows = base(S.storesid, func.max(models.Store.storename), *sums).outerjoin(
                models.Store, (models.Store.user_id == S.user_id) & (models.Store.storesid == S.storesid)
            ).group_by(S.storesid).order_by(
                func.sum(S.transaction_subtotal).desc()).limit(limit).all()
            return [{"storesid": r[0], "store": r[1], "receipts": r[2], "qty": float(r[3]), "amount": float(r[4])}
                    for r in rows]
        q = base(S).order_by(S.created_datetime.desc())

    # ---- sales_lines (dates come from the parent receipt) ------------------
    elif table == "sales_lines":
        def base(*cols):
            q = db.query(*cols).select_from(L).join(
                S, (S.user_id == L.user_id) & (S.sid == L.document_sid)
            ).filter(L.user_id == uid)
            q = _date_filters(q, S.created_datetime, filters)
            if filters.get("storesid"):
                q = q.filter(S.storesid == str(filters["storesid"]))
            if filters.get("item_sid"):
                q = q.filter(L.invn_sbs_item_sid == str(filters["item_sid"]))
            return q

        qty = func.coalesce(func.sum(L.quantity), 0)
        amount = func.coalesce(func.sum(L.quantity * L.price), 0)
        cost = func.coalesce(func.sum(L.quantity * L.cost), 0)
        if group_by == "total":
            r = base(qty, amount, cost).first()
            return {"qty": float(r[0]), "amount": float(r[1]), "cost": float(r[2]),
                    "gross_margin": float(r[1]) - float(r[2])}
        if group_by == "date":
            day = func.date(S.created_datetime)
            rows = base(day, qty, amount, cost).group_by(day).order_by(day.desc()).limit(limit).all()
            return [{"date": str(r[0]), "qty": float(r[1]), "amount": float(r[2]), "cost": float(r[3])}
                    for r in sorted(rows, key=lambda r: str(r[0]))]
        if group_by == "store":
            rows = base(S.storesid, func.max(models.Store.storename), qty, amount, cost).outerjoin(
                models.Store, (models.Store.user_id == S.user_id) & (models.Store.storesid == S.storesid)
            ).group_by(S.storesid).order_by(amount.desc()).limit(limit).all()
            return [{"storesid": r[0], "store": r[1], "qty": float(r[2]), "amount": float(r[3]), "cost": float(r[4])}
                    for r in rows]
        if group_by == "item":
            rows = base(L.invn_sbs_item_sid, func.max(I.description1), func.max(I.sku), qty, amount, cost
                        ).outerjoin(
                I, (I.user_id == L.user_id) & (I.sid == L.invn_sbs_item_sid)
            ).group_by(L.invn_sbs_item_sid).order_by(
                (amount if order_by == "amount" else qty).desc()).limit(limit).all()
            return [{"item_sid": r[0], "item": r[1] or "Unknown", "sku": r[2], "qty": float(r[3]),
                     "amount": float(r[4]), "cost": float(r[5])} for r in rows]
        q = base(L)

    # ---- inventory (current snapshot, no dates) ----------------------------
    elif table == "inventory":
        def base(*cols):
            q = db.query(*cols).select_from(Inv).filter(Inv.user_id == uid)
            if filters.get("storesid"):
                q = q.filter(Inv.qtystoresid == str(filters["storesid"]))
            if filters.get("item_sid"):
                q = q.filter(Inv.sid == str(filters["item_sid"]))
            return q

        on_hand = func.coalesce(func.sum(Inv.qtyqty), 0)
        if group_by == "total":
            r = base(on_hand, func.count(func.distinct(Inv.sid))).first()
            return {"on_hand_qty": float(r[0]), "items": r[1]}
        if group_by == "store":
            rows = base(Inv.qtystoresid, func.max(models.Store.storename), on_hand).outerjoin(
                models.Store, (models.Store.user_id == Inv.user_id) & (models.Store.storesid == Inv.qtystoresid)
            ).group_by(Inv.qtystoresid).order_by(on_hand.desc()).limit(limit).all()
            return [{"storesid": r[0], "store": r[1], "on_hand_qty": float(r[2])} for r in rows]
        if group_by == "item":
            rows = base(Inv.sid, func.max(I.description1), func.max(I.sku), on_hand).outerjoin(
                I, (I.user_id == Inv.user_id) & (I.sid == Inv.sid)
            ).group_by(Inv.sid).order_by(on_hand.desc()).limit(limit).all()
            return [{"item_sid": r[0], "item": r[1] or "Unknown", "sku": r[2], "on_hand_qty": float(r[3])}
                    for r in rows]
        q = base(Inv)

    # ---- everything else: raw rows -----------------------------------------
    else:
        table_map = {
            "items": (I, None, "sid"),
            "stores": (models.Store, None, None),
            "receiving": (models.Receiving, models.Receiving.recvdate, "itemsid"),
            "transfers": (models.Transfer, models.Transfer.transdate, "itemsid"),
            "adjustments": (models.Adjustment, models.Adjustment.adjdate, "itemsid"),
            "open_pos": (models.OpenPO, None, "sid"),
        }
        if table not in table_map:
            return {"error": f"Unknown table: {table}. Available: sales_documents, sales_lines, "
                             f"inventory, {', '.join(table_map)}"}
        model, date_col, item_col = table_map[table]
        q = db.query(model).filter(model.user_id == uid)
        if date_col is not None:
            q = _date_filters(q, date_col, filters).order_by(date_col.desc())
        if item_col and filters.get("item_sid"):
            q = q.filter(getattr(model, item_col) == str(filters["item_sid"]))
        if filters.get("storesid") and hasattr(model, "storesid"):
            q = q.filter(model.storesid == str(filters["storesid"]))
        if table == "items" and filters.get("search"):
            term = f"%{filters['search']}%"
            q = q.filter(or_(I.description1.ilike(term), I.description2.ilike(term),
                             I.sku.ilike(term), I.upc.ilike(term), I.alu.ilike(term)))
        if group_by == "total":
            return {"rows": q.count()}

    rows = q.limit(limit).all()
    return [{col.name: getattr(r, col.name) for col in r.__table__.columns
             if col.name not in ("id", "user_id")} for r in rows]

# ---------------------------------------------------------------------------
# Onboarding
# ---------------------------------------------------------------------------
@app.post("/onboard", response_model=schemas.StandardResponse)
def onboard(payload: schemas.OnboardPayload, authorization: Optional[str] = Header(None),
            db: Session = Depends(get_db)):
    """Create or update an account (userID) and return its upload token.

    The caller must send "Authorization: Bearer <ONBOARD_TOKEN>" (set on Render).
    Each call issues a new upload token and replaces any earlier one for that userID."""
    if not settings.onboard_token:
        raise HTTPException(status_code=503, detail="Onboarding is not configured on the server")
    sent = authorization.split(" ", 1)[1] if authorization and authorization.startswith("Bearer ") else ""
    if not secrets.compare_digest(sent.encode(), settings.onboard_token.encode()):
        raise HTTPException(status_code=401, detail="Invalid onboarding token")

    user = db.query(models.User).filter(models.User.user_id == payload.userID).first()
    if not user:
        user = models.User(user_id=payload.userID)
        db.add(user)
        db.flush()

    if payload.storecode:
        user.storecode = payload.storecode

    plain_token = security.create_long_term_token(payload.userID)
    user.api_key_hash = security.hash_api_key(plain_token)
    db.commit()

    return {"status": "ok", "token": plain_token, "message": "Account created/updated"}

# ---------------------------------------------------------------------------
# Main upload endpoint
# ---------------------------------------------------------------------------
upload_log = logging.getLogger("mma.upload")

# The fields each upload type stores: (document/row fields, line fields).
# Anything else in an upload is not saved, and is logged as "ignored" so missing
# columns are noticed. Keep these in step with the _handle_* functions below.
_DOC_LINE = {"itemsid", "cost"}
UPLOAD_FIELDS = {
    "subsidiaries": ({"sbssid", "sbsno", "sbsname", "currencycode"}, set()),
    "stores": ({"storesid", "sbsno", "storeno", "storecode", "storename", "address1", "address2",
                "address3", "address4", "address5", "address6", "zip"}, set()),
    "items": ({"sid", "sku", "upc", "alu", "description1", "description2", "vendorcode", "dcscode",
               "sbsno", "stylesid", "noninventory", "orderable", "kittype", "cost", "price",
               "lastsolddate", "lastrcvddate", "lastrcvdcost"}, set()),
    "inventory": ({"sid", "qtystoresid", "qtysbssid", "qtyqty"}, set()),
    "open_pos": ({"itemsid", "storesid", "sbssid", "qty_on_order", "po_number"}, set()),
    "sales": ({"sid", "store_sid", "bt_cuid", "subsidiary_number", "store_number", "status",
               "receipt_type", "order_type", "document_number", "workstation_name", "sold_qty",
               "return_qty", "order_qty", "transaction_subtotal", "sale_total_tax_amt",
               "transaction_total_amt", "sale_total_amt", "total_fee_amt", "order_total_amt",
               "order_total_tax_amt", "created_datetime", "modified_datetime", "items"},
              {"invn_sbs_item_sid", "quantity", "price", "original_price", "cost",
               "total_discount_amount", "order_quantity_filled", "item_type", "upc", "alu"}),
    "receiving": ({"docsid", "storesid", "sbssid", "recvdate", "items"}, _DOC_LINE | {"qty"}),
    "transfers": ({"docsid", "storesid", "sbssid", "transdate", "items"}, _DOC_LINE | {"qty"}),
    "adjustments": ({"docsid", "storesid", "sbssid", "adjdate", "items"}, _DOC_LINE | {"deltaqty"}),
    "logins": ({"logins"}, {"username", "email"}),
}
_LINE_KEY = {"logins": "logins"}  # where each type keeps its lines (default "items")
_ignored_reported = set()  # (account, type, fields) already logged by this process


def _log_ignored_fields(upload_type, payload, user):
    """Warn about fields an upload sends that are not stored. Each distinct set is
    logged once per account and type until the service restarts (uploads come in
    many batches with the same fields)."""
    row_fields, line_fields = UPLOAD_FIELDS[upload_type]
    line_key = _LINE_KEY.get(upload_type, "items")
    ignored = {f"(top level) {k}" for k in (payload.model_extra or {})}
    for row in payload.data or []:
        if not isinstance(row, dict):
            continue
        ignored.update(k for k in row if k not in row_fields)
        for line in (row.get(line_key) or []) if line_fields else []:
            if isinstance(line, dict):
                ignored.update(f"{line_key}.{k}" for k in line if k not in line_fields)
    if not ignored:
        return
    key = (user.user_id, upload_type, frozenset(ignored))
    if key in _ignored_reported:
        return
    _ignored_reported.add(key)
    upload_log.warning("%s upload for %s: these fields are not stored: %s",
                       upload_type, user.user_id, ", ".join(sorted(ignored)))

@app.post("/upload", response_model=schemas.StandardResponse)
def upload(
    payload: schemas.UploadPayload,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if payload.userID != user.user_id:
        upload_log.warning("Upload rejected: userID %s does not match the token's account %s",
                           payload.userID, user.user_id)
        raise HTTPException(status_code=403, detail="userID does not match token")

    # Always capture Claude credentials if present on the payload
    if payload.claudeKey:
        user.claude_key_encrypted = security.encrypt_claude_key(payload.claudeKey)
    if payload.claudeModel:
        user.claude_model = payload.claudeModel

    upload_type = payload.uploadType.lower()

    if upload_type == "subsidiaries":
        _handle_subsidiaries(payload, user, db)
    elif upload_type == "stores":
        _handle_stores(payload, user, db)
    elif upload_type == "items":
        _handle_items(payload, user, db)
    elif upload_type == "inventory":
        _handle_inventory(payload, user, db)
    elif upload_type == "open_pos":
        _handle_open_pos(payload, user, db)
    elif upload_type == "sales":
        _handle_sales(payload, user, db)
    elif upload_type == "receiving":
        _handle_receiving(payload, user, db)
    elif upload_type == "transfers":
        _handle_transfers(payload, user, db)
    elif upload_type == "adjustments":
        _handle_adjustments(payload, user, db)
    elif upload_type == "logins":
        _handle_logins(payload, user, db)
    else:
        upload_log.warning("Upload from %s with unknown uploadType %r ignored",
                           user.user_id, payload.uploadType)
        return {"status": "error", "message": f"Unknown uploadType: {payload.uploadType}"}

    db.commit()
    upload_log.info("%s upload for %s: %d rows (uploadTime %s)",
                    upload_type, user.user_id, len(payload.data or []), payload.uploadTime)
    _log_ignored_fields(upload_type, payload, user)
    return {"status": "ok", "message": f"Processed {upload_type}"}

# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def _handle_subsidiaries(payload, user, db):
    for row in payload.data or []:
        existing = db.query(models.Subsidiary).filter_by(
            user_id=user.user_id, sbssid=row.get("sbssid")
        ).first()
        if existing:
            existing.sbsno = row.get("sbsno")
            existing.sbsname = row.get("sbsname")
            existing.currencycode = row.get("currencycode")
        else:
            db.add(models.Subsidiary(
                user_id=user.user_id,
                sbssid=row.get("sbssid"),
                sbsno=row.get("sbsno"),
                sbsname=row.get("sbsname"),
                currencycode=row.get("currencycode")
            ))

def _handle_stores(payload, user, db):
    for row in payload.data or []:
        existing = db.query(models.Store).filter_by(
            user_id=user.user_id, storesid=row.get("storesid")
        ).first()
        if existing:
            for field in ["sbsno", "storeno", "storecode", "storename",
                          "address1", "address2", "address3", "address4",
                          "address5", "address6", "zip"]:
                setattr(existing, field, row.get(field))
        else:
            db.add(models.Store(user_id=user.user_id, **{k: row.get(k) for k in [
                "storesid", "sbsno", "storeno", "storecode", "storename",
                "address1", "address2", "address3", "address4", "address5", "address6", "zip"
            ]}))

def _to_decimal(val):
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None

def _handle_items(payload, user, db):
    for row in payload.data or []:
        existing = db.query(models.Item).filter_by(
            user_id=user.user_id, sid=row.get("sid")
        ).first()
        fields = {
            "sku": row.get("sku"),
            "upc": row.get("upc"),
            "alu": row.get("alu"),
            "description1": row.get("description1"),
            "description2": row.get("description2"),
            "vendorcode": row.get("vendorcode"),
            "dcscode": row.get("dcscode"),
            "sbsno": row.get("sbsno"),
            "stylesid": str(row.get("stylesid")) if row.get("stylesid") is not None else None,
            "noninventory": row.get("noninventory"),
            "orderable": row.get("orderable"),
            "kittype": row.get("kittype"),
            "cost": _to_decimal(row.get("cost")),
            "price": _to_decimal(row.get("price")),
            "lastsolddate": row.get("lastsolddate"),
            "lastrcvddate": row.get("lastrcvddate"),
            "lastrcvdcost": _to_decimal(row.get("lastrcvdcost")),
        }
        if existing:
            for k, v in fields.items():
                setattr(existing, k, v)
        else:
            db.add(models.Item(user_id=user.user_id, sid=row.get("sid"), **fields))

def _handle_inventory(payload, user, db):
    for row in payload.data or []:
        existing = db.query(models.Inventory).filter_by(
            user_id=user.user_id,
            sid=row.get("sid"),
            qtystoresid=row.get("qtystoresid"),
            qtysbssid=row.get("qtysbssid")
        ).first()
        if existing:
            existing.qtyqty = row.get("qtyqty")
        else:
            db.add(models.Inventory(
                user_id=user.user_id,
                sid=row.get("sid"),
                qtystoresid=row.get("qtystoresid"),
                qtysbssid=row.get("qtysbssid"),
                qtyqty=row.get("qtyqty")
            ))

def _handle_open_pos(payload, user, db):
    """Open POs are a snapshot sent in several batches that share one uploadTime.

    - Rows from any other uploadTime belong to an older snapshot and are deleted.
    - A row is identified by (po_number, item sid, storesid). If a batch is re-sent,
      its rows replace the ones already loaded for this snapshot.
    - The same PO/item/store appearing more than once in one batch is a duplicate
      (e.g. PO 5001 in Retail Pro); only the first one is kept.
    """
    from sqlalchemy import or_
    snapshot = (payload.uploadTime or "").strip()

    merged = {}
    for row in payload.data or []:
        storesid = row.get("storesid")
        itemsid = row.get("itemsid")
        key = (str(row.get("po_number")), str(itemsid), str(storesid))
        qty = _to_decimal(row.get("qty_on_order")) or 0
        if key not in merged:
            merged[key] = dict(
                user_id=user.user_id,
                sid=itemsid,
                storesid=storesid,
                sbssid=row.get("sbssid"),
                qty_on_order=qty,
                po_number=row.get("po_number"),
                upload_time=snapshot,
            )

    if snapshot:
        # Drop older snapshots.
        db.query(models.OpenPO).filter(
            models.OpenPO.user_id == user.user_id,
            or_(models.OpenPO.upload_time != snapshot, models.OpenPO.upload_time.is_(None)),
        ).delete(synchronize_session=False)
        # Drop rows of this snapshot that this batch re-sends.
        po_numbers = {k[0] for k in merged}
        if po_numbers:
            for existing in db.query(models.OpenPO).filter(
                models.OpenPO.user_id == user.user_id,
                models.OpenPO.upload_time == snapshot,
                models.OpenPO.po_number.in_(po_numbers),
            ):
                if (str(existing.po_number), str(existing.sid), str(existing.storesid)) in merged:
                    db.delete(existing)
        db.flush()

    for values in merged.values():
        db.add(models.OpenPO(**values))

def _handle_sales(payload, user, db):
    for doc in payload.data or []:
        existing = db.query(models.SalesDocument).filter_by(
            user_id=user.user_id, sid=doc.get("sid")
        ).first()
        if not existing:
            existing = models.SalesDocument(user_id=user.user_id, sid=doc.get("sid"))
            db.add(existing)
        for field in ["bt_cuid", "subsidiary_number", "store_number", "status", "receipt_type",
                      "order_type", "document_number", "workstation_name"]:
            setattr(existing, field, doc.get(field))
        for field in ["sold_qty", "return_qty", "order_qty", "transaction_subtotal",
                      "sale_total_tax_amt", "transaction_total_amt", "sale_total_amt",
                      "total_fee_amt", "order_total_amt", "order_total_tax_amt"]:
            setattr(existing, field, _to_decimal(doc.get(field)))
        existing.storesid = (str(doc.get("store_sid") or "").strip() or None)
        for dt_field in ["created_datetime", "modified_datetime"]:
            if doc.get(dt_field):
                try:
                    setattr(existing, dt_field, datetime.fromisoformat(doc[dt_field].replace("Z", "+00:00")))
                except Exception:
                    pass
        db.flush()
        db.query(models.SalesLine).filter_by(
            user_id=user.user_id, document_sid=doc.get("sid")
        ).delete()
        for line in doc.get("items") or []:
            db.add(models.SalesLine(
                document_sid=doc.get("sid"),
                user_id=user.user_id,
                invn_sbs_item_sid=line.get("invn_sbs_item_sid"),
                quantity=_to_decimal(line.get("quantity")),
                price=_to_decimal(line.get("price")),
                original_price=_to_decimal(line.get("original_price")),
                cost=_to_decimal(line.get("cost")),
                total_discount_amount=_to_decimal(line.get("total_discount_amount")),
                order_quantity_filled=_to_decimal(line.get("order_quantity_filled")),
                item_type=line.get("item_type"),
                upc=line.get("upc"),
                alu=line.get("alu")
            ))

def _parse_upload_datetime(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None

def _load_documents(model, payload, user, db, date_field, qty_field):
    """Load receiving / transfer / adjustment documents so that re-sending a
    document replaces it instead of duplicating it.

    Format: one entry per document, with its lines in "items":
      {"docsid", "storesid", "sbssid", <date_field>, "items": [{"itemsid", <qty_field>, "cost"}]}

    Every document in the upload has its existing lines deleted before the new
    lines are inserted. If a document appears more than once in the same upload,
    the last copy wins. Entries without a docsid or an items list are skipped.
    """
    docs = {}  # docsid -> document entry
    for entry in payload.data or []:
        if not isinstance(entry, dict) or not entry.get("docsid") or not isinstance(entry.get("items"), list):
            upload_log.warning("%s upload for %s: skipped entry without docsid/items: %.200r",
                           payload.uploadType, user.user_id, entry)
            continue
        docs[str(entry["docsid"])] = entry

    if docs:
        db.query(model).filter(
            model.user_id == user.user_id,
            model.doc_sid.in_(list(docs)),
        ).delete(synchronize_session=False)

    def text(value):
        return str(value).strip() or None if value is not None else None

    for doc_sid, doc in docs.items():
        for line in doc["items"]:
            db.add(model(**{
                "user_id": user.user_id,
                "doc_sid": doc_sid,
                "itemsid": text(line.get("itemsid")),
                "storesid": text(doc.get("storesid")),
                "sbssid": text(doc.get("sbssid")),
                qty_field: _to_decimal(line.get(qty_field)) or 0,  # empty quantity = 0
                "cost": _to_decimal(line.get("cost")),
                date_field: _parse_upload_datetime(doc.get(date_field)),
            }))

def _handle_receiving(payload, user, db):
    _load_documents(models.Receiving, payload, user, db, date_field="recvdate", qty_field="qty")

def _handle_transfers(payload, user, db):
    _load_documents(models.Transfer, payload, user, db, date_field="transdate", qty_field="qty")

def _handle_adjustments(payload, user, db):
    _load_documents(models.Adjustment, payload, user, db, date_field="adjdate", qty_field="deltaqty")

def _handle_logins(payload, user, db):
    """The uploader sends the list of people (email addresses) who may use the dashboard:
      "data": [{"logins": [{"username": "a@b.com"}, ...]}]
    Each person sets their own password on the web site. Emails left out of the
    upload lose dashboard access (an upload listing nobody changes nothing)."""
    wanted = set()
    for row in payload.data or []:
        for login in (row.get("logins") or []) if isinstance(row, dict) else []:
            raw = login.get("username") or login.get("email") if isinstance(login, dict) else None
            email = _norm_email(raw)
            if email:
                wanted.add(email)
            else:
                auth_log.warning("Logins upload for %s: ignored invalid entry %r", user.user_id, login)

    added, reactivated, removed = [], [], []
    for email in sorted(wanted):
        existing = db.query(models.DashboardUser).filter_by(email=email).first()
        if not existing:
            db.add(models.DashboardUser(user_id=user.user_id, email=email, active=True))
            added.append(email)
        elif existing.user_id != user.user_id:
            auth_log.warning("Logins upload for %s: %s already belongs to account %s; skipped",
                             user.user_id, email, existing.user_id)
        elif not existing.active:
            existing.active = True
            reactivated.append(email)

    if wanted:
        for dash_user in db.query(models.DashboardUser).filter(
                models.DashboardUser.user_id == user.user_id,
                models.DashboardUser.active.is_(True)):
            if dash_user.email not in wanted:
                removed.append(dash_user.email)
                dash_user.active = False
                dash_user.reset_token_hash = None
                db.query(models.DashboardSession).filter(
                    models.DashboardSession.dashboard_user_id == dash_user.id).delete()
    else:
        auth_log.warning("Logins upload for %s listed no valid emails; dashboard users unchanged",
                         user.user_id)
    for label, emails in (("added", added), ("reactivated", reactivated), ("removed", removed)):
        if emails:
            auth_log.info("Logins upload for %s: %s %s", user.user_id, label, ", ".join(emails))

@app.get("/health")
def health():
    return {"status": "ok"}
