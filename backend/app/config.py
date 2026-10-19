from urllib.parse import quote_plus

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DB_HOST: str = "localhost"
    DB_PORT: int = 5432
    DB_NAME: str = "insta_crm"
    DB_USER: str = "postgres"
    DB_PASSWORD: str = ""
    # Full URL override (Neon/Render etc.). When set, wins over the parts.
    DB_URL: str = ""
    # Empty means "generate one on first run" (see `jwt_secret`). A shipped
    # default would let anyone mint a valid admin token.
    JWT_SECRET: str = ""
    JWT_EXPIRE_MINUTES: int = 720
    CORS_ORIGINS: str = "http://localhost:3000"

    @property
    def jwt_secret(self) -> str:
        """A real secret, stable across restarts.

        Reads JWT_SECRET when set; otherwise keeps a random one in a
        git-ignored file next to the app (owner-only permissions) so logins
        survive a restart without a guessable fallback in the source.
        """
        if self.JWT_SECRET.strip():
            return self.JWT_SECRET.strip()
        from pathlib import Path

        path = Path(__file__).resolve().parent.parent / ".jwt_secret"
        try:
            existing = path.read_text(encoding="utf-8").strip()
            if existing:
                return existing
        except OSError:
            pass
        import secrets

        generated = secrets.token_urlsafe(48)
        try:
            path.write_text(generated, encoding="utf-8")
            path.chmod(0o600)
        except OSError:
            pass  # read-only disk: still safer than a shared default
        return generated

    @property
    def DATABASE_URL(self) -> str:
        if self.DB_URL:
            return self.DB_URL
        return (
            f"postgresql+psycopg://{quote_plus(self.DB_USER)}:{quote_plus(self.DB_PASSWORD)}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    class Config:
        env_file = ".env"


settings = Settings()
