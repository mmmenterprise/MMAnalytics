from sqlalchemy import Column, String, Integer, Numeric, DateTime, Text, ForeignKey, Boolean, BigInteger
from sqlalchemy.orm import relationship
from datetime import datetime
from database import Base

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String(50), unique=True, index=True, nullable=False)  # Retail Pro userID
    storecode = Column(String(10), nullable=True)  # store code from onboard
    email = Column(String(255), unique=True, index=True, nullable=True)
    password_hash = Column(String(255), nullable=True)
    api_key_hash = Column(String(255), nullable=True)  # hash of the long-term Bearer token
    claude_key_encrypted = Column(Text, nullable=True)
    claude_model = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class OnboardingToken(Base):
    __tablename__ = "onboarding_tokens"
    token = Column(String(128), primary_key=True)
    expires_at = Column(DateTime, nullable=False)
    used = Column(Boolean, default=False)

class Subsidiary(Base):
    __tablename__ = "subsidiaries"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), ForeignKey("users.user_id"), index=True)
    sbssid = Column(String(30), index=True)
    sbsno = Column(Integer)
    sbsname = Column(String(255))
    currencycode = Column(String(10))

class Store(Base):
    __tablename__ = "stores"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), ForeignKey("users.user_id"), index=True)
    storesid = Column(String(30), index=True)
    sbsno = Column(Integer)
    storeno = Column(Integer)
    storecode = Column(String(10))
    storename = Column(String(255))
    address1 = Column(String(255))
    address2 = Column(String(255))
    address3 = Column(String(255))
    address4 = Column(String(255))
    address5 = Column(String(255))
    address6 = Column(String(255))
    zip = Column(String(20))

class Item(Base):
    __tablename__ = "items"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), ForeignKey("users.user_id"), index=True)
    sid = Column(String(30), index=True)  # item SID
    sku = Column(String(50))
    upc = Column(String(50))
    alu = Column(String(50))
    description1 = Column(String(255))
    description2 = Column(String(255))
    vendorcode = Column(String(50))
    dcscode = Column(String(50))
    sbsno = Column(Integer)
    stylesid = Column(String(30))
    noninventory = Column(Boolean, default=False)
    orderable = Column(Boolean, default=True)
    kittype = Column(Integer)
    cost = Column(Numeric(14, 4))
    price = Column(Numeric(14, 4))
    lastsolddate = Column(String(30))
    lastrcvddate = Column(String(30))
    lastrcvdcost = Column(Numeric(14, 4))

class Inventory(Base):
    __tablename__ = "inventory"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), index=True)
    sid = Column(String(30), index=True)          # item SID
    qtystoresid = Column(String(30), index=True)  # store SID
    qtysbssid = Column(String(30), index=True)    # subsidiary SID
    qtyqty = Column(Numeric(12, 2))

class Adjustment(Base):
    __tablename__ = "adjustments"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), index=True)
    doc_sid = Column(String(30), index=True)      # adjustment document sid (not unique)
    itemsid = Column(String(30), index=True)      # item sid
    storesid = Column(String(30), index=True)
    sbssid = Column(String(30), index=True)
    deltaqty = Column(Numeric(12, 2))             # quantity CHANGE (+ or -)
    cost = Column(Numeric(14, 4))
    adjdate = Column(DateTime)

class Transfer(Base):
    __tablename__ = "transfers"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), index=True)
    doc_sid = Column(String(30), index=True)      # transfer document sid (not unique)
    itemsid = Column(String(30), index=True)      # item sid
    storesid = Column(String(30), index=True)     # store transferring out
    sbssid = Column(String(30), index=True)
    qty = Column(Numeric(12, 2))
    cost = Column(Numeric(14, 4))
    transdate = Column(DateTime)

class Receiving(Base):
    __tablename__ = "receiving"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), index=True)
    doc_sid = Column(String(30), index=True)      # receiving document sid (not unique)
    itemsid = Column(String(30), index=True)      # item sid
    storesid = Column(String(30), index=True)
    sbssid = Column(String(30), index=True)
    qty = Column(Numeric(12, 2))
    cost = Column(Numeric(14, 4))
    recvdate = Column(DateTime)

class OpenPO(Base):
    __tablename__ = "open_pos"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), index=True)
    sid = Column(String(30), index=True)          # item SID (sent as "itemsid")
    storesid = Column(String(30), index=True)
    sbssid = Column(String(30), index=True)
    qty_on_order = Column(Numeric(12, 2))
    po_number = Column(String(50))
    upload_time = Column(String(50), index=True)  # uploadTime of the snapshot this row came from

class SalesDocument(Base):
    __tablename__ = "sales_documents"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), index=True)
    sid = Column(String(30), index=True)  # document ID
    bt_cuid = Column(String(50))
    subsidiary_number = Column(String(20))
    store_number = Column(String(20))
    sold_qty = Column(Numeric(12, 2))
    return_qty = Column(Numeric(12, 2))
    order_qty = Column(Numeric(12, 2))
    status = Column(String(10))
    receipt_type = Column(String(10))
    order_type = Column(String(20))
    transaction_subtotal = Column(Numeric(14, 2))
    sale_total_tax_amt = Column(Numeric(14, 2))
    transaction_total_amt = Column(Numeric(14, 2))
    created_datetime = Column(DateTime)
    modified_datetime = Column(DateTime)
    document_number = Column(String(50))
    workstation_name = Column(String(100))

class SalesLine(Base):
    __tablename__ = "sales_lines"
    id = Column(Integer, primary_key=True)
    document_sid = Column(String(30), index=True)
    user_id = Column(String(50), index=True)
    invn_sbs_item_sid = Column(String(30), index=True)  # item SID
    quantity = Column(Numeric(12, 2))
    price = Column(Numeric(12, 2))
    original_price = Column(Numeric(12, 2))
    cost = Column(Numeric(12, 2))
    total_discount_amount = Column(Numeric(12, 2))
    item_type = Column(String(10))
    upc = Column(String(50))
    alu = Column(String(50))


class DashboardUser(Base):
    """A person who can sign in to the web dashboard for an account.
    The uploader sends the list of emails; each person sets their own password."""
    __tablename__ = "dashboard_users"
    id = Column(Integer, primary_key=True)
    user_id = Column(String(50), ForeignKey("users.user_id"), index=True, nullable=False)  # account
    email = Column(String(255), unique=True, index=True, nullable=False)  # stored lowercase
    password_hash = Column(String(255), nullable=True)   # null until they set a password
    active = Column(Boolean, default=True, nullable=False)
    reset_token_hash = Column(String(64), unique=True, index=True, nullable=True)
    reset_expires_at = Column(DateTime, nullable=True)
    reset_sent_at = Column(DateTime, nullable=True)
    password_set_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class DashboardSession(Base):
    """One signed-in browser. Separate from the uploader's API token."""
    __tablename__ = "dashboard_sessions"
    id = Column(Integer, primary_key=True)
    token_hash = Column(String(64), unique=True, index=True, nullable=False)
    dashboard_user_id = Column(Integer, ForeignKey("dashboard_users.id"), index=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)
