from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict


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
    # Optional second login secret, checked only after the password is valid.
    # This is an extra shared password, NOT a real MFA factor. Empty disables
    # the second step. Set it as an environment secret, never in frontend code.
    LOGIN_SECURITY_KEY: str = ""

    # "production" turns off API docs, enables HSTS behind HTTPS and refuses
    # wildcard CORS. Keep the default development-friendly.
    APP_ENV: str = "development"
    DEBUG: bool = False
    # Optional comma list, e.g. "localhost,127.0.0.1,*.hf.space". Empty keeps
    # the old permissive host behaviour for existing deployments.
    ALLOWED_HOSTS: str = ""
    # Set only when a reverse proxy you control overwrites X-Forwarded-For.
    TRUST_PROXY: bool = False

    MAX_BODY_BYTES: int = 1_000_000
    RATE_LIMIT_PER_MINUTE: int = 240
    RATE_LIMIT_WRITES_PER_MINUTE: int = 30
    # Local dev creates/backfills tables on startup. The Docker production
    # stack runs the separate `migrate` service as the schema owner instead,
    # then the API connects with a DML-only role (AUTO_SCHEMA=false).
    AUTO_SCHEMA: bool = True
    MEDIA_URL_TTL_SEC: int = 43_200  # 12 h signed media links
    MAX_TARGETS: int = 200

    # Operations: logging + release identity.
    LOG_LEVEL: str = "INFO"
    # JSON is the default in production regardless of this flag; set it to
    # true in development when you want machine-readable lines too.
    LOG_JSON: bool = False
    APP_VERSION: str = "1.0.0"
    GIT_SHA: str = ""  # injected by CI / the container build (optional)

    # Operations: Prometheus metrics + optional Sentry error reporting.
    # Empty token means /metrics is reachable only on the private network
    # (nginx blocks it at the public edge). Set a long random value to require
    # `Authorization: Bearer <token>` or `X-Metrics-Token` even internally.
    METRICS_TOKEN: str = ""
    SENTRY_DSN: str = ""
    # 0.0 disables performance tracing; errors are still reported.
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0

    # First super-admin created by `python -m app.seed`. The password always
    # comes from ADMIN_PASSWORD; the old hard-coded "harsh" is still accepted
    # so existing deployments keep working.
    ADMIN_USERNAME: str = "admin"

    @property
    def jwt_secret(self) -> str:
        """A real secret, stable across restarts.

        Reads JWT_SECRET when set; otherwise keeps a random one in a
        git-ignored file next to the app (owner-only permissions) so logins
        survive a restart without a guessable fallback in the source.
        """
        if self.JWT_SECRET.strip():
            return self.JWT_SECRET.strip()
        if self.is_production:
            # Never generate an ephemeral secret in production: it invalidates
            # every session on restart and makes multi-container deploys
            # disagree about token signatures.
            raise RuntimeError("JWT_SECRET must be set in production.")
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
        origins = [o.strip().rstrip("/") for o in self.CORS_ORIGINS.split(",") if o.strip()]
        if self.is_production and "*" in origins:
            # Credentials + wildcard is both invalid and dangerous. Fail closed.
            raise RuntimeError("CORS_ORIGINS must list explicit origins in production.")
        return origins

    @property
    def hosts_list(self) -> list[str]:
        return [h.strip() for h in self.ALLOWED_HOSTS.split(",") if h.strip()]

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.strip().lower() in ("production", "prod")

    def validate_production(self) -> None:
        """Fail at startup instead of running with an insecure default."""
        if not self.is_production:
            return
        if self.DEBUG:
            raise RuntimeError("DEBUG must be false when APP_ENV=production.")
        secret = self.JWT_SECRET.strip()
        if len(secret) < 32 or secret.lower() in {
            "secret", "change-me", "changeme", "your-secret", "test"
        }:
            raise RuntimeError(
                "JWT_SECRET must be a random value of at least 32 characters in production."
            )
        if not self.hosts_list:
            raise RuntimeError(
                "ALLOWED_HOSTS must list the public hostname(s) in production."
            )
        # Triggers the explicit-origin check (wildcard is refused).
        self.cors_list

    # Read backend/.env; unknown keys are ignored so a shared environment
    # (Docker, CI) can carry extra variables without breaking startup.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
