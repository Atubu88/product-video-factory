from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WEBUI_", env_file=".env", extra="ignore")

    app_name: str = "OpenClaw Web Wrapper"
    app_env: str = "dev"
    app_host: str = "127.0.0.1"
    app_port: int = 8080

    log_path: Path = Field(default=Path("logs/web-ui.log"))
    max_log_lines: int = 300
    max_log_bytes: int = 128_000
    admin_token: str = ""


settings = Settings()
