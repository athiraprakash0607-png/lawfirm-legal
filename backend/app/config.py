from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[2] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./legal_workspace.db"
    jwt_secret: str = "dev-change-this-secret-at-least-32-chars"
    jwt_expire_minutes: int = 720
    file_encryption_key: str = ""
    upload_storage_dir: str = "./storage/encrypted_files"
    max_upload_mb: int = 20
    ai_mode: str = "demo"
    sample_data_dir: str = "../sample_data"
    frontend_origin: str = "http://localhost:3000"


settings = Settings()
