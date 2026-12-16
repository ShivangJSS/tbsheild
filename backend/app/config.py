"""Settings, read from the environment or backend/.env (never committed)."""
import re
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(Path(__file__).resolve().parent.parent / ".env"), extra="ignore",
                                      hide_input_in_errors=True)      # a start-up error must never print a password or key

    database_url: str
    test_database_url: str = ""
    jwt_secret: str
    environment: str = "local"            # local | staging | production
    rate_limit: str = "on"                # "off" only for automated tests
    trusted_proxies: str = ""             # comma-separated addresses of our own reverse proxies
    web_origins: str = ""                 # comma-separated origins of the web MIS (required outside local)
    public_prefix: str = ""               # path the public sees in front of /api, e.g. "/tbshield" when served from a sub-folder
    timezone: str = "Asia/Kolkata"        # "today" (voucher validity, dose days, test dates) follows the programme's local date
    lab_min_app_version: str = ""         # e.g. "1.3.0": the lab app must say (X-App-Version) that it is at least this version. Empty: any version
    web_dir: str = ""                     # where the web MIS pages are (default: the web folder next to backend). The page gate reads them from here
    uploads_dir: str = ""                 # where lab attachments are kept (default: backend/uploads)

    # WhatsApp. Everything is off unless it is set here.
    whatsapp_mode: str = "off"            # off | test (only the numbers below) | live (production only)
    whatsapp_provider: str = "none"       # none | fake (local tests only) | directapi (the real one: off or test only, see below)
    whatsapp_api_url: str = ""            # the full https address for sending, confirmed by the provider. There is no default on purpose
    whatsapp_api_key: SecretStr = SecretStr("")
    whatsapp_waba_number: str = ""        # our WhatsApp business number with the country code, e.g. 91XXXXXXXXXX
    whatsapp_test_numbers: str = ""       # comma-separated 10-digit numbers; their owners have agreed to receive test messages
    whatsapp_english_for_all: bool = False  # True only if REACH agrees: English messages for people who chose another language
    whatsapp_save_text: bool = False      # True only if REACH agrees: keep the words people send us, so staff can read them
    whatsapp_session_messages: bool = False  # True only if REACH agrees to the texts: ordinary messages and automatic replies, for 24 hours after a number writes to us
    whatsapp_send_reports: bool = False   # True only if REACH agrees: send the lab report PDF, which shows the result (family members share phones)
    whatsapp_webhook_secret: str = ""     # proves that a call to the webhook is genuine; without it every call is refused
    whatsapp_webhook_auth: str = "signature"  # signature (X-Hub-Signature-256) | token (the secret itself in the X-Webhook-Token header, or as Authorization: Bearer)
    whatsapp_webhook_url: str = ""        # the public address given to the provider. It is only checked and shown: the route itself is fixed
    whatsapp_webhook_path_key: str = ""   # only for a gateway that cannot send a header: a long random last part of the address, .../webhooks/whatsapp/<key>.
                                          # Weaker than a header (an address is shown in the gateway's settings and in web server logs). Empty: that address does not exist
    whatsapp_verify_token: str = ""       # for the provider's one-time address check (GET). Not the same value as the secret: it travels in the address
    meet_connected: bool = False          # True: each consultation gets a real Google Meet room from Google (needs the three GOOGLE_ keys).
                                          # False: a placeholder until the coordinator pastes a link. Either way only a real link is sent
    google_client_id: str = ""            # OAuth client of the Google Workspace project with the Meet REST API on
    google_client_secret: SecretStr = SecretStr("")
    google_refresh_token: SecretStr = SecretStr("")   # given once by a Workspace admin, scope meetings.space.created
    public_base_url: str = ""             # public address of the API, e.g. https://example.org/tbshield/api/v1 (for QR pictures)

    @property
    def test_number_list(self) -> list[str]:
        return [n.strip() for n in self.whatsapp_test_numbers.split(",") if n.strip()]

    @property
    def trusted_proxy_list(self) -> list[str]:
        return [p.strip() for p in self.trusted_proxies.split(",") if p.strip()]

    @property
    def web_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.web_origins.split(",") if o.strip()]

    def directapi_problems(self) -> list[str]:
        out, key = [], self.whatsapp_api_key.get_secret_value()
        try:
            u = urlsplit(self.whatsapp_api_url)
            good = u.scheme == "https" and u.hostname and not (u.username or u.password or u.query or u.fragment) and u.path == "/REST/directApi/message"
        except ValueError:
            good = False
        if not good:
            out.append("WHATSAPP_API_URL must be the full https address ending in /REST/directApi/message")
        if not re.fullmatch(r"[!-~]+", key):
            out.append("WHATSAPP_API_KEY is missing or has spaces")
        if not re.fullmatch(r"91[6-9][0-9]{9}", self.whatsapp_waba_number):
            out.append("WHATSAPP_WABA_NUMBER must be 91 and the 10-digit number")
        # Test mode reaches only WHATSAPP_TEST_NUMBERS. A reply we do not know is marked Unknown and never sent again by itself.
        # Live stays closed until the provider's error replies are known and real webhook calls have been tested.
        if self.whatsapp_mode == "live":
            out.append("WHATSAPP_MODE=live is not possible yet: the provider's error replies are not known, and no real webhook call has been tested")
        if self.whatsapp_mode == "test" and not self.whatsapp_webhook_secret:
            out.append("WHATSAPP_MODE=test needs WHATSAPP_WEBHOOK_SECRET: without the webhook we would never know what was delivered")
        return out

    def webhook_url_ok(self) -> bool:
        try:
            u = urlsplit(self.whatsapp_webhook_url)
            good = u.scheme == "https" and u.hostname and not (u.username or u.password or u.query or u.fragment) and u.path.endswith("/api/v1/webhooks/whatsapp")
        except ValueError:
            return False
        return bool(good) and (not self.public_base_url or self.whatsapp_webhook_url == self.public_base_url.rstrip("/") + "/webhooks/whatsapp")

    @model_validator(mode="after")
    def refuse_unsafe_settings(self):
        """The service does not start with a weak or leftover configuration."""
        problems = []
        if len(self.jwt_secret) < 32 or "CHANGE_ME" in self.jwt_secret:
            problems.append("JWT_SECRET must be a random value of at least 32 characters")
        if "CHANGE_ME" in self.database_url:
            problems.append("DATABASE_URL still has the placeholder password")
        if self.whatsapp_mode not in ("off", "test", "live"):
            problems.append("WHATSAPP_MODE must be off, test or live")
        if self.whatsapp_provider not in ("none", "fake", "directapi"):
            problems.append("WHATSAPP_PROVIDER must be none, fake or directapi")
        if self.meet_connected and not (self.google_client_id.strip() and self.google_client_secret.get_secret_value().strip() and self.google_refresh_token.get_secret_value().strip()):
            problems.append("MEET_CONNECTED=true needs GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and GOOGLE_REFRESH_TOKEN")
        if self.whatsapp_provider == "fake" and self.environment != "local":
            problems.append("the fake WhatsApp provider is for local use only")
        if self.whatsapp_mode == "live" and self.environment != "production":
            problems.append("WHATSAPP_MODE=live is allowed only in production")
        if self.whatsapp_mode != "off" and self.whatsapp_provider == "none":
            problems.append("set WHATSAPP_PROVIDER before switching WhatsApp on")
        if self.whatsapp_provider == "directapi":
            problems += self.directapi_problems()
        if any(not re.fullmatch(r"[6-9][0-9]{9}", n) for n in self.test_number_list):
            problems.append("WHATSAPP_TEST_NUMBERS must be 10-digit mobile numbers separated by commas")
        if self.whatsapp_mode == "test" and not self.test_number_list:
            problems.append("WHATSAPP_MODE=test needs WHATSAPP_TEST_NUMBERS")
        if self.whatsapp_webhook_secret and len(self.whatsapp_webhook_secret) < 32:
            problems.append("WHATSAPP_WEBHOOK_SECRET must have at least 32 characters")
        if self.whatsapp_webhook_auth not in ("signature", "token"):
            problems.append("WHATSAPP_WEBHOOK_AUTH must be signature or token")
        if self.whatsapp_webhook_url and not self.webhook_url_ok():
            problems.append("WHATSAPP_WEBHOOK_URL must be the full https address ending in /api/v1/webhooks/whatsapp, and match PUBLIC_BASE_URL if that is set")
        if self.whatsapp_verify_token and (not re.fullmatch(r"[A-Za-z0-9_-]{32,}", self.whatsapp_verify_token) or self.whatsapp_verify_token == self.whatsapp_webhook_secret):
            problems.append("WHATSAPP_VERIFY_TOKEN must have at least 32 letters, digits, - or _, and differ from WHATSAPP_WEBHOOK_SECRET")
        if self.whatsapp_webhook_path_key and (not re.fullmatch(r"[A-Za-z0-9_-]{40,128}", self.whatsapp_webhook_path_key)
                                               or self.whatsapp_webhook_path_key in (self.whatsapp_webhook_secret, self.whatsapp_verify_token)):
            problems.append("WHATSAPP_WEBHOOK_PATH_KEY must have 40 to 128 letters, digits, - or _, and differ from the secret and the verify token")
        if self.whatsapp_webhook_path_key and self.environment == "production":
            problems.append("WHATSAPP_WEBHOOK_PATH_KEY is not allowed in production: the provider must send a header or a signature")
        if self.lab_min_app_version and not re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,2}", self.lab_min_app_version):
            problems.append("LAB_MIN_APP_VERSION must look like 1.3.0")
        if self.environment not in ("local", "staging", "production"):
            problems.append("ENVIRONMENT must be local, staging or production")
        if self.environment != "local":
            if self.rate_limit == "off":
                problems.append("RATE_LIMIT cannot be off outside local")
            if not self.web_origin_list or any(not o.startswith("https://") for o in self.web_origin_list):
                problems.append("WEB_ORIGINS must list the https origin(s) of the web MIS")
            if "127.0.0.1" in self.database_url and "tbshield:" in self.database_url and self.database_url.count("@") != 1:
                problems.append("DATABASE_URL is not valid")
        if problems:
            raise ValueError("Unsafe configuration: " + "; ".join(problems))
        return self


settings = Settings()
