from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_ENV: str = "development"
    MAX_FILE_SIZE_MB: int = 100
    FILE_RETENTION_DAYS: int = 5
    DATA_DIR: Path = Path("./data")
    MODELS_DIR: Path = Path(__file__).resolve().parent.parent.parent / "models"
    FONTS_DIR: Path = Path(__file__).resolve().parent.parent / "fonts"

    EDIT_TEXT_MAX_PAGES: int = 50
    UPSCALE_MAX_INPUT_PIXELS: int = 25_000_000
    UPSCALE_MAX_OUTPUT_PIXELS: int = 100_000_000
    UPSCALE_MAX_FILES: int = 10

    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    VALKEY_URL: str = "redis://localhost:6379/0"
    CELERY_TASK_ALWAYS_EAGER: bool = True

    COOKIE_SECURE: bool = False
    CSRF_SECRET: str = "dev-csrf-secret-change-in-prod"
    CLAMAV_ENABLED: bool = False
    CLAMAV_HOST: str = "clamav"
    CLAMAV_PORT: int = 3310

    JOB_TIME_LIMIT_SECONDS: int = 300
    RATE_LIMIT_UPLOADS: str = "30/minute"
    RATE_LIMIT_JOBS: str = "60/minute"

    @property
    def max_file_size_bytes(self) -> int:
        return self.MAX_FILE_SIZE_MB * 1024 * 1024

    @property
    def uploads_dir(self) -> Path:
        return self.DATA_DIR / "uploads"

    @property
    def results_dir(self) -> Path:
        return self.DATA_DIR / "results"

    @property
    def db_path(self) -> Path:
        return self.DATA_DIR / "cubelovepdf.db"


settings = Settings()
