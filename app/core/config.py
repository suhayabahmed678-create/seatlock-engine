from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env",extra="ignore")
    database_url:str = "postgresql+asyncpg://seatlock:seatlock@localhost:5433/seatlock"
    database_pool_size: int = 20
    database_max_overflow: int = 10

    hold_ttl_seconds: int =600
    webhook_secret: str
    webhook_tolerance_seconds: int = 300
    run_expiry_worker: bool = True
    expiry_interval_seconds: float = 30
    expiry_batch_size: int = 500


@lru_cache()
def get_settings() -> Settings:
    return Settings()