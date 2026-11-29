from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from the environment with the ``APP_`` prefix."""

    model_config = SettingsConfigDict(env_prefix="APP_", env_file=".env", extra="ignore")

    log_level: str = "INFO"
    validate_responses: bool = True
    database_url: str = "postgresql+asyncpg://app:app@localhost:5432/app"
    database_echo: bool = False
    # Messages of every kind the service takes in an hour; above it answers 429.
    hourly_message_limit: int = 30
    # Largest request body taken, in bytes. The longest legal body is about 62 KB when every
    # character is escaped in JSON (\\uXXXX or a surrogate pair); unescaped it is about 25 KB.
    max_body_bytes: int = 73728
