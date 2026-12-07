from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    database_url: str = "postgresql://user:password@localhost:5432/mma"
    secret_key: str = "change-me-in-production-use-env"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24 * 30  # 30 days for long-term tokens
    onboard_token: str = ""   # ONBOARD_TOKEN: shared secret the uploader sends to /onboard
    encryption_key: str = "change-me-32-byte-key-for-fernet!!"  # must be url-safe base64 32 bytes in prod

    # Dashboard sign-in
    session_days: int = 30                        # how long a dashboard sign-in lasts
    password_reset_minutes: int = 60              # how long a set/reset-password link works
    frontend_url: str = "https://mmanalyticsnow.com"  # where set-password.html is served

    # Outgoing email (password links)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""                           # defaults to smtp_user

    class Config:
        env_file = ".env"

settings = Settings()

engine = create_engine(settings.database_url)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
