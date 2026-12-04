from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
from typing import Optional
from pydantic import BaseModel

from database import get_db, engine, Base, settings
import models
import schemas
import security

# Create tables
Base.metadata.create_all(bind=engine)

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
class LoginRequest(BaseModel):
    email: str
    password: str

@app.post("/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.email == payload.email).first()
    if not user or not user.password_hash:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not security.verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    # Issue a fresh long-term token for the session
    plain_token = security.create_long_term_token(user.user_id)
    user.api_key_hash = security.hash_api_key(plain_token)
    db.commit()

    return {"status": "ok", "token": plain_token}

# ---------------------------------------------------------------------------
# Dashboard endpoints
# ---------------------------------------------------------------------------
def _period_cutoff(period: str):
    now = datetime.utcnow()
    if period == "30d":
        return now - timedelta(days=30)
    if period == "mtd":
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if period == "ytd":
        return now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return now - timedelta(days=7)  # default 7d

@app.get("/dashboard/stores")
def dashboard_stores(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    stores = db.query(models.Store.storecode, models.Store.storename, models.Store.storesid).filter(
        models.Store.user_id == user.user_id
    ).all()
    return [{"storecode": s[0], "storename": s[1], "storesid": s[2]} for s in stores]

@app.get("/dashboard/summary")
def dashboard_summary(
    period: str = "7d",
    store: str = "all",
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from sqlalchemy import func
    cutoff = _period_cutoff(period)

    # Sales aggregates for the period (including COGS from lines)
    sales_q = db.query(
        func.coalesce(func.sum(models.SalesDocument.sold_qty), 0),
        func.coalesce(func.sum(models.SalesDocument.transaction_total_amt), 0)
    ).filter(
        models.SalesDocument.user_id == user.user_id,
        models.SalesDocument.created_datetime >= cutoff
    ).first()

    sold_qty = float(sales_q[0] or 0)
    sold_p = float(sales_q[1] or 0)

    # COGS from sales lines
    cogs = db.query(
        func.coalesce(func.sum(models.SalesLine.quantity * models.SalesLine.cost), 0)
    ).join(
        models.SalesDocument,
        (models.SalesDocument.user_id == models.SalesLine.user_id) &
        (models.SalesDocument.sid == models.SalesLine.document_sid)
    ).filter(
        models.SalesLine.user_id == user.user_id,
        models.SalesDocument.created_datetime >= cutoff
    ).scalar() or 0
    cogs = float(cogs)
    gross_margin = sold_p - cogs

    # Inventory totals (current on-hand)
    inv_q = db.query(
        func.coalesce(func.sum(models.Inventory.qtyqty), 0)
    ).filter(models.Inventory.user_id == user.user_id).scalar() or 0
    on_hand_qty = float(inv_q)

    # Approximate inventory cost (on-hand * item cost)
    inv_cost = db.query(
        func.coalesce(func.sum(models.Inventory.qtyqty * models.Item.cost), 0)
    ).join(
        models.Item,
        (models.Item.user_id == models.Inventory.user_id) &
        (models.Item.sid == models.Inventory.sid)
    ).filter(models.Inventory.user_id == user.user_id).scalar() or 0
    inv_cost = float(inv_cost)

    # Metrics
    turn = (sold_qty / on_hand_qty) if on_hand_qty else 0
    gmroi = (gross_margin / inv_cost) if inv_cost else 0
    stock_sales = (on_hand_qty / sold_qty) if sold_qty else 0
    sell_thru = (sold_qty / (sold_qty + on_hand_qty) * 100) if (sold_qty + on_hand_qty) else 0

    stockout_risks = db.query(func.count(models.Inventory.id)).filter(
        models.Inventory.user_id == user.user_id,
        models.Inventory.qtyqty <= 2
    ).scalar() or 0

    excess_inventory = db.query(func.count(models.Inventory.id)).filter(
        models.Inventory.user_id == user.user_id,
        models.Inventory.qtyqty >= 50
    ).scalar() or 0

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
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from sqlalchemy import func
    cutoff = _period_cutoff(period)

    try:
        if metric in ("sold_qty", "sold_p"):
            if metric == "sold_qty":
                agg = func.coalesce(func.sum(models.SalesDocument.sold_qty), 0)
            else:
                agg = func.coalesce(func.sum(models.SalesDocument.transaction_total_amt), 0)

            current = db.query(
                func.date(models.SalesDocument.created_datetime).label("day"),
                agg
            ).filter(
                models.SalesDocument.user_id == user.user_id,
                models.SalesDocument.created_datetime >= cutoff
            ).group_by(func.date(models.SalesDocument.created_datetime)).order_by("day").all()

            return {
                "metric": metric,
                "current": [{"date": str(r[0]), "value": float(r[1])} for r in current]
            }

        # Inventory-based metrics
        return _calc_inventory_metrics(metric, cutoff, user, db)
    except Exception as e:
        return {"metric": metric, "current": [], "error": str(e)}

def _calc_inventory_metrics(metric, cutoff, user, db):
    from sqlalchemy import func
    current_oh = db.query(func.coalesce(func.sum(models.Inventory.qtyqty), 0)).filter(
        models.Inventory.user_id == user.user_id
    ).scalar() or 0
    current_oh = float(current_oh)

    # Get daily sales with cost for GM
    daily_sales = db.query(
        func.date(models.SalesDocument.created_datetime).label("day"),
        func.coalesce(func.sum(models.SalesDocument.sold_qty), 0),
        func.coalesce(func.sum(models.SalesDocument.transaction_total_amt), 0)
    ).filter(
        models.SalesDocument.user_id == user.user_id,
        models.SalesDocument.created_datetime >= cutoff
    ).group_by(func.date(models.SalesDocument.created_datetime)).all()
    sales_by_day = {str(r[0]): {"qty": float(r[1]), "amt": float(r[2])} for r in daily_sales}

    # Daily COGS from sales lines
    daily_cogs = db.query(
        func.date(models.SalesDocument.created_datetime).label("day"),
        func.coalesce(func.sum(models.SalesLine.quantity * models.SalesLine.cost), 0)
    ).join(
        models.SalesDocument,
        (models.SalesDocument.user_id == models.SalesLine.user_id) &
        (models.SalesDocument.sid == models.SalesLine.document_sid)
    ).filter(
        models.SalesLine.user_id == user.user_id,
        models.SalesDocument.created_datetime >= cutoff
    ).group_by(func.date(models.SalesDocument.created_datetime)).all()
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
    ).group_by(func.date(models.Receiving.recvdate)).all()
    recv_by_day = {str(r[0]): float(r[1]) for r in daily_recv}

    # Get daily transfers out
    daily_trans = db.query(
        func.date(models.Transfer.transdate).label("day"),
        func.coalesce(func.sum(models.Transfer.qty), 0)
    ).filter(
        models.Transfer.user_id == user.user_id,
        models.Transfer.transdate >= cutoff
    ).group_by(func.date(models.Transfer.transdate)).all()
    trans_by_day = {str(r[0]): float(r[1]) for r in daily_trans}

    # Get daily adjustments
    daily_adj = db.query(
        func.date(models.Adjustment.adjdate).label("day"),
        func.coalesce(func.sum(models.Adjustment.deltaqty), 0)
    ).filter(
        models.Adjustment.user_id == user.user_id,
        models.Adjustment.adjdate >= cutoff
    ).group_by(func.date(models.Adjustment.adjdate)).all()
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

@app.get("/dashboard/items")
def dashboard_items(
    period: str = "7d",
    store: str = "all",
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from sqlalchemy import func
    cutoff = _period_cutoff(period)

    # Per-item sales in period (with actual cost)
    sales_by_item = db.query(
        models.SalesLine.invn_sbs_item_sid,
        func.coalesce(func.sum(models.SalesLine.quantity), 0).label("sold_qty"),
        func.coalesce(func.sum(models.SalesLine.quantity * models.SalesLine.price), 0).label("sold_p"),
        func.coalesce(func.sum(models.SalesLine.quantity * models.SalesLine.cost), 0).label("cogs")
    ).join(
        models.SalesDocument,
        (models.SalesDocument.user_id == models.SalesLine.user_id) &
        (models.SalesDocument.sid == models.SalesLine.document_sid)
    ).filter(
        models.SalesLine.user_id == user.user_id,
        models.SalesDocument.created_datetime >= cutoff
    ).group_by(models.SalesLine.invn_sbs_item_sid).all()

    sales_map = {r[0]: {"sold_qty": float(r[1] or 0), "sold_p": float(r[2] or 0), "cogs": float(r[3] or 0)} for r in sales_by_item}

    # Inventory + item info
    inv_rows = db.query(
        models.Inventory.sid,
        models.Inventory.qtystoresid,
        models.Inventory.qtyqty,
        models.Item.description1,
        models.Item.cost,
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
        models.Inventory.user_id == user.user_id
    ).limit(200).all()

    results = []
    for sid, storesid, on_hand, desc, cost, store_name in inv_rows:
        s = sales_map.get(sid, {"sold_qty": 0, "sold_p": 0, "cogs": 0})
        sold_qty = s["sold_qty"]
        sold_p = s["sold_p"]
        cogs = s["cogs"]
        on_hand = float(on_hand or 0)
        cost = float(cost or 0)
        gross_margin = sold_p - cogs

        turn = (sold_qty / on_hand) if on_hand else 0
        inv_cost = on_hand * cost
        gmroi = (gross_margin / inv_cost) if inv_cost else 0
        stock_sales = (on_hand / sold_qty) if sold_qty else 0
        sell_thru = (sold_qty / (sold_qty + on_hand) * 100) if (sold_qty + on_hand) else 0
        stockout = on_hand <= 2
        excess = on_hand >= 50

        results.append({
            "sid": sid,
            "description": desc or sid,
            "store_name": store_name or storesid,
            "sold_qty": round(sold_qty, 1),
            "sold_p": f"${sold_p:,.2f}",
            "turn": round(turn, 2),
            "gmroi": round(gmroi, 2),
            "stock_sales": round(stock_sales, 2),
            "sell_thru": f"{sell_thru:.1f}%",
            "stockout": "Yes" if stockout else "No",
            "excess": "Yes" if excess else "No"
        })

    # Sort by sold_qty descending
    results.sort(key=lambda x: x["sold_qty"], reverse=True)
    return results[:100]

@app.get("/dashboard/recommendations")
def dashboard_recommendations(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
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
class AskRequest(BaseModel):
    question: str

@app.post("/ask")
def ask_ai(payload: AskRequest, user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.claude_key_encrypted:
        return {"answer": "No Claude API key configured. Upload data with a claudeKey to enable AI."}

    try:
        import httpx
        claude_key = security.decrypt_claude_key(user.claude_key_encrypted)
        model = user.claude_model or "claude-sonnet-4-20250514"

        # Define tools Claude can use to query the database
        # General query tool - Claude specifies what it needs
        tools = [
            {
                "name": "query_data",
                "description": """Query the retail database. You write the query parameters based on the schema below.

TABLES AND COLUMNS:

sales_documents:
  sid (document ID), user_id, created_datetime, modified_datetime, 
  sold_qty, return_qty, order_qty, transaction_total_amt, transaction_subtotal,
  sale_total_tax_amt, store_number, subsidiary_number, document_number, 
  status, receipt_type, order_type, workstation_name, bt_cuid

sales_lines:
  document_sid, user_id, invn_sbs_item_sid (item SID), quantity, price, 
  original_price, cost, total_discount_amount, upc, alu, item_type

inventory:
  sid (item SID), user_id, qtystoresid (store SID), qtysbssid (subsidiary SID), qtyqty (on-hand)

items:
  sid, user_id, sku, upc, alu, description1, description2, vendorcode, 
  dcscode, sbsno, cost, price, lastsolddate, lastrcvddate, lastrcvdcost

stores:
  storesid, user_id, storecode, storename, sbsno, storeno, 
  address1, address2, address3, address4, address5, address6, zip

receiving:
  doc_sid, user_id, itemsid (item SID), storesid, sbssid, qty, cost, recvdate

transfers:
  doc_sid, user_id, itemsid (item SID), storesid, sbssid, qty, cost, transdate

adjustments:
  doc_sid, user_id, itemsid (item SID), storesid, sbssid, deltaqty, cost, adjdate

open_pos:
  sid (item SID), user_id, storesid, sbssid, qty_on_order, po_number

subsidiaries:
  sbssid, user_id, sbsno, sbsname, currencycode

Use filters for date ranges (start_date, end_date). Use group_by for aggregations ('date' or 'item').""",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "table": {"type": "string", "description": "Table to query"},
                        "filters": {"type": "object", "description": "Filter conditions"},
                        "group_by": {"type": "string", "description": "Aggregation: 'date' or 'item'"},
                        "order_by": {"type": "string", "description": "Sort field"},
                        "limit": {"type": "integer", "description": "Max rows"}
                    },
                    "required": ["table"]
                }
            }
        ]
            {
                "name": "query_inventory",
                "description": "Query current inventory levels.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "item": {"type": "string", "description": "Item description or SID"},
                        "store": {"type": "string", "description": "Store code or 'all'"}
                    }
                }
            }
        ]

        # First call to Claude
        resp = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": claude_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json"
            },
            json={
                "model": model,
                "max_tokens": 1024,
                "tools": tools,
                "messages": [
                    {"role": "user", "content": payload.question}
                ]
            },
            timeout=30
        )
        resp.raise_for_status()
        data = resp.json()

        # If Claude wants to use a tool, execute it
        if data.get("stop_reason") == "tool_use":
            tool_use = next((c for c in data.get("content", []) if c.get("type") == "tool_use"), None)
            if tool_use:
                tool_name = tool_use["name"]
                tool_input = tool_use.get("input", {})
                tool_result = _execute_tool(tool_name, tool_input, user, db)

                # Send tool result back to Claude
                resp2 = httpx.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": claude_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json"
                    },
                    json={
                        "model": model,
                        "max_tokens": 1024,
                        "tools": tools,
                        "messages": [
                            {"role": "user", "content": payload.question},
                            {"role": "assistant", "content": data["content"]},
                            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_use["id"], "content": str(tool_result)}]}
                        ]
                    },
                    timeout=30
                )
                resp2.raise_for_status()
                data = resp2.json()

        answer = ""
        for block in data.get("content", []):
            if block.get("type") == "text":
                answer += block.get("text", "")
        return {"answer": answer or "No response from Claude."}
    except Exception as e:
        return {"answer": f"Error calling Claude: {str(e)}"}

def _execute_tool(name, inputs, user, db):
    from sqlalchemy import func, text
    if name != "query_data":
        return {"error": "Unknown tool"}

    table = inputs.get("table", "").lower()
    filters = inputs.get("filters", {})
    group_by = inputs.get("group_by")
    order_by = inputs.get("order_by")
    limit = min(inputs.get("limit", 50), 100)

    # Map table names to models
    table_map = {
        "sales_documents": models.SalesDocument,
        "sales_lines": models.SalesLine,
        "inventory": models.Inventory,
        "items": models.Item,
        "stores": models.Store,
        "receiving": models.Receiving,
        "transfers": models.Transfer,
        "adjustments": models.Adjustment,
        "open_pos": models.OpenPO,
    }
    model = table_map.get(table)
    if not model:
        return {"error": f"Unknown table: {table}. Available: {list(table_map.keys())}"}

    q = db.query(model).filter(model.user_id == user.user_id)

    # Apply date filters
    date_col = None
    if hasattr(model, "created_datetime"):
        date_col = model.created_datetime
    elif hasattr(model, "recvdate"):
        date_col = model.recvdate
    elif hasattr(model, "transdate"):
        date_col = model.transdate
    elif hasattr(model, "adjdate"):
        date_col = model.adjdate

    if date_col is not None:
        if filters.get("start_date"):
            q = q.filter(date_col >= filters["start_date"])
        if filters.get("end_date"):
            q = q.filter(date_col <= filters["end_date"])

    # Group by if requested
    if group_by == "date" and date_col is not None:
        if table == "sales_documents":
            q = db.query(
                func.date(date_col).label("date"),
                func.sum(model.sold_qty).label("qty"),
                func.sum(model.transaction_total_amt).label("amount")
            ).filter(model.user_id == user.user_id)
            if filters.get("start_date"):
                q = q.filter(date_col >= filters["start_date"])
            if filters.get("end_date"):
                q = q.filter(date_col <= filters["end_date"])
            rows = q.group_by(func.date(date_col)).limit(limit).all()
            return [{"date": str(r[0]), "qty": float(r[1] or 0), "amount": float(r[2] or 0)} for r in rows]
        elif table == "sales_lines":
            q = db.query(
                models.Item.description1,
                func.sum(models.SalesLine.quantity).label("qty"),
                func.sum(models.SalesLine.quantity * models.SalesLine.price).label("amount")
            ).join(
                models.SalesDocument,
                (models.SalesDocument.user_id == models.SalesLine.user_id) &
                (models.SalesDocument.sid == models.SalesLine.document_sid)
            ).outerjoin(
                models.Item,
                (models.Item.user_id == models.SalesLine.user_id) &
                (models.Item.sid == models.SalesLine.invn_sbs_item_sid)
            ).filter(models.SalesLine.user_id == user.user_id)
            if filters.get("start_date"):
                q = q.filter(models.SalesDocument.created_datetime >= filters["start_date"])
            if filters.get("end_date"):
                q = q.filter(models.SalesDocument.created_datetime <= filters["end_date"])
            rows = q.group_by(models.Item.description1).order_by(func.sum(models.SalesLine.quantity).desc()).limit(limit).all()
            return [{"item": r[0] or "Unknown", "qty": float(r[1] or 0), "amount": float(r[2] or 0)} for r in rows]

    # Default: return raw rows
    rows = q.limit(limit).all()
    result = []
    for r in rows:
        row_dict = {}
        for col in r.__table__.columns:
            val = getattr(r, col.name)
            if hasattr(val, "isoformat"):
                val = val.isoformat()
            elif isinstance(val, (int, float)):
                val = float(val) if val else 0
            row_dict[col.name] = val
        result.append(row_dict)
    return result[:limit]

    elif name == "query_inventory":
        q = db.query(
            models.Item.description1,
            models.Inventory.qtyqty,
            models.Store.storecode
        ).outerjoin(models.Item, (models.Item.user_id == models.Inventory.user_id) & (models.Item.sid == models.Inventory.sid)
        ).outerjoin(models.Store, (models.Store.user_id == models.Inventory.user_id) & (models.Store.storesid == models.Inventory.qtystoresid)
        ).filter(models.Inventory.user_id == user.user_id)
        item = inputs.get("item")
        if item:
            q = q.filter(models.Item.description1.ilike(f"%{item}%"))
        rows = q.limit(50).all()
        return [{"item": r[0] or "", "qty": float(r[1] or 0), "store": r[2] or ""} for r in rows]

    elif name == "query_items":
        search = inputs.get("search", "")
        q = db.query(models.Item.description1, models.Item.sku, models.Item.upc, models.Item.cost, models.Item.price).filter(
            models.Item.user_id == user.user_id
        )
        if search:
            q = q.filter(
                (models.Item.description1.ilike(f"%{search}%")) |
                (models.Item.sku.ilike(f"%{search}%")) |
                (models.Item.upc.ilike(f"%{search}%"))
            )
        rows = q.limit(50).all()
        return [{"desc": r[0], "sku": r[1], "upc": r[2], "cost": float(r[3] or 0), "price": float(r[4] or 0)} for r in rows]

    elif name == "query_receiving":
        start = inputs.get("start_date")
        end = inputs.get("end_date")
        q = db.query(
            func.date(models.Receiving.recvdate).label("day"),
            func.sum(models.Receiving.qty)
        ).filter(models.Receiving.user_id == user.user_id)
        if start:
            q = q.filter(models.Receiving.recvdate >= start)
        if end:
            q = q.filter(models.Receiving.recvdate <= end)
        rows = q.group_by(func.date(models.Receiving.recvdate)).all()
        return [{"date": str(r[0]), "qty": float(r[1] or 0)} for r in rows]

    elif name == "query_transfers":
        start = inputs.get("start_date")
        end = inputs.get("end_date")
        q = db.query(
            func.date(models.Transfer.transdate).label("day"),
            func.sum(models.Transfer.qty)
        ).filter(models.Transfer.user_id == user.user_id)
        if start:
            q = q.filter(models.Transfer.transdate >= start)
        if end:
            q = q.filter(models.Transfer.transdate <= end)
        rows = q.group_by(func.date(models.Transfer.transdate)).all()
        return [{"date": str(r[0]), "qty": float(r[1] or 0)} for r in rows]

    elif name == "query_adjustments":
        start = inputs.get("start_date")
        end = inputs.get("end_date")
        q = db.query(
            func.date(models.Adjustment.adjdate).label("day"),
            func.sum(models.Adjustment.deltaqty)
        ).filter(models.Adjustment.user_id == user.user_id)
        if start:
            q = q.filter(models.Adjustment.adjdate >= start)
        if end:
            q = q.filter(models.Adjustment.adjdate <= end)
        rows = q.group_by(func.date(models.Adjustment.adjdate)).all()
        return [{"date": str(r[0]), "delta": float(r[1] or 0)} for r in rows]

    elif name == "query_open_pos":
        q = db.query(
            models.OpenPO.sid,
            models.OpenPO.qty_on_order,
            models.OpenPO.po_number
        ).filter(models.OpenPO.user_id == user.user_id)
        rows = q.limit(50).all()
        return [{"item_sid": r[0], "qty_on_order": float(r[1] or 0), "po": r[2]} for r in rows]

    return {"error": "Unknown tool"}

# ---------------------------------------------------------------------------
# Onboarding
# ---------------------------------------------------------------------------
@app.get("/onboard/token", response_model=schemas.OnboardTokenResponse)
def get_onboarding_token(db: Session = Depends(get_db)):
    token = security.create_onboarding_token()
    expires = datetime.utcnow() + timedelta(minutes=settings.onboarding_token_expire_minutes)
    db_token = models.OnboardingToken(token=token, expires_at=expires)
    db.add(db_token)
    db.commit()
    return {"token": token, "expires_in": settings.onboarding_token_expire_minutes * 60}

@app.post("/onboard", response_model=schemas.StandardResponse)
def onboard(payload: schemas.OnboardPayload, db: Session = Depends(get_db)):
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
@app.post("/upload", response_model=schemas.StandardResponse)
def upload(
    payload: schemas.UploadPayload,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if payload.userID != user.user_id:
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
        return {"status": "error", "message": f"Unknown uploadType: {payload.uploadType}"}

    db.commit()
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
    for row in payload.data or []:
        db.add(models.OpenPO(
            user_id=user.user_id,
            sid=row.get("sid"),
            storesid=row.get("storesid") or row.get("qtystoresid"),
            sbssid=row.get("sbssid") or row.get("qtysbssid"),
            qty_on_order=row.get("qty_on_order") or row.get("qtyqty"),
            po_number=row.get("po_number")
        ))

def _handle_sales(payload, user, db):
    for doc in payload.data or []:
        existing = db.query(models.SalesDocument).filter_by(
            user_id=user.user_id, sid=doc.get("sid")
        ).first()
        if not existing:
            existing = models.SalesDocument(user_id=user.user_id, sid=doc.get("sid"))
            db.add(existing)
        for field in ["bt_cuid", "subsidiary_number", "store_number", "sold_qty",
                      "return_qty", "order_qty", "status", "receipt_type", "order_type",
                      "transaction_subtotal", "sale_total_tax_amt", "transaction_total_amt",
                      "document_number", "workstation_name"]:
            setattr(existing, field, doc.get(field))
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
                quantity=line.get("quantity"),
                price=line.get("price"),
                original_price=line.get("original_price"),
                cost=line.get("cost"),
                total_discount_amount=line.get("total_discount_amount"),
                item_type=line.get("item_type"),
                upc=line.get("upc"),
                alu=line.get("alu")
            ))

def _handle_adjustments(payload, user, db):
    for row in payload.data or []:
        adjdate = None
        if row.get("adjdate"):
            try:
                adjdate = datetime.fromisoformat(row["adjdate"].replace("Z", "+00:00"))
            except Exception:
                pass
        db.add(models.Adjustment(
            user_id=user.user_id,
            doc_sid=row.get("sid"),
            itemsid=row.get("itemsid"),
            storesid=row.get("storesid"),
            sbssid=row.get("sbssid"),
            deltaqty=_to_decimal(row.get("deltaqty")),
            cost=_to_decimal(row.get("cost")),
            adjdate=adjdate
        ))

def _handle_transfers(payload, user, db):
    for row in payload.data or []:
        transdate = None
        if row.get("transdate"):
            try:
                transdate = datetime.fromisoformat(row["transdate"].replace("Z", "+00:00"))
            except Exception:
                pass
        db.add(models.Transfer(
            user_id=user.user_id,
            doc_sid=row.get("sid"),
            itemsid=row.get("itemsid"),
            storesid=row.get("storesid"),
            sbssid=row.get("sbssid"),
            qty=_to_decimal(row.get("qty")),
            cost=_to_decimal(row.get("cost")),
            transdate=transdate
        ))

def _handle_receiving(payload, user, db):
    for row in payload.data or []:
        recvdate = None
        if row.get("recvdate"):
            try:
                recvdate = datetime.fromisoformat(row["recvdate"].replace("Z", "+00:00"))
            except Exception:
                pass
        db.add(models.Receiving(
            user_id=user.user_id,
            doc_sid=row.get("sid"),
            itemsid=row.get("itemsid"),
            storesid=row.get("storesid"),
            sbssid=row.get("sbssid"),
            qty=_to_decimal(row.get("qty")),
            cost=_to_decimal(row.get("cost")),
            recvdate=recvdate
        ))

def _handle_logins(payload, user, db):
    # claudeKey / claudeModel live on the payload itself
    if payload.claudeKey:
        user.claude_key_encrypted = security.encrypt_claude_key(payload.claudeKey)
    if payload.claudeModel:
        user.claude_model = payload.claudeModel

    for row in payload.data or []:
        # Nested format: {"logins": [{"username": "...", "password": "..."}]}
        logins = row.get("logins") or []
        for login in logins:
            username = login.get("username") or login.get("email")
            password = login.get("password")
            if username:
                user.email = str(username).rstrip("=")
            if password:
                user.password_hash = security.hash_password(str(password).rstrip("="))

        # Flat format fallback
        if row.get("email"):
            user.email = str(row.get("email")).rstrip("=")
        if row.get("password"):
            user.password_hash = security.hash_password(str(row.get("password")).rstrip("="))

        # Also check row-level claude fields just in case
        if row.get("claudeKey"):
            user.claude_key_encrypted = security.encrypt_claude_key(row.get("claudeKey"))
        if row.get("claudeModel"):
            user.claude_model = row.get("claudeModel")

@app.get("/health")
def health():
    return {"status": "ok"}
