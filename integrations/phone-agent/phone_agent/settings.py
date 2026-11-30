from pathlib import Path
from typing import Annotated
from uuid import UUID

from pydantic import SecretStr, StringConstraints
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parents[1]
DEFAULT_AGENT_NAME = "bbh-phone-agent"
CALLBACK_METADATA = "facts-callback"
INBOUND_ROOM_PREFIX = "sip-bbh-"
CALLBACK_ROOM_PREFIX = "sip-facts-"

PhoneNumber = Annotated[str, StringConstraints(pattern=r"^\+[1-9][0-9]{6,14}$")]
SipHost = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]+\.sip\.livekit\.cloud$")]
CallbackUser = Annotated[str, StringConstraints(pattern=r"^bbh-facts-[a-f0-9]{32}$")]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ROOT / ".env"),
        extra="ignore",
        hide_input_in_errors=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return init_settings, dotenv_settings, env_settings, file_secret_settings


class LiveKitSettings(Settings):
    livekit_url: str
    livekit_api_key: str
    livekit_api_secret: SecretStr
    livekit_agent_name: str = DEFAULT_AGENT_NAME
    livekit_staff_agent_name: str = ""


class AgentSettings(LiveKitSettings):
    gradium_api_key: SecretStr
    gradium_language: str = "en"
    gradium_staff_language: str = "any"
    gradium_voice_id: str = ""
    google_api_key: SecretStr
    gemini_model: str = "gemini-3.8-flash"
    gemini_voice_model: str = "gemini-3.8-live"
    gemini_voice_name: str = "Puck"
    gemini_thinking_level: str = "NONE"
    api_internal_url: str = "http://127.0.0.1:8000"
    voice_service_token: SecretStr = SecretStr("")


class RouteSettings(LiveKitSettings):
    livekit_sip_host: SipHost
    vonage_voice_number: PhoneNumber


class InboundSettings(RouteSettings):
    phone_agent_test_handset: PhoneNumber


class CallbackRouteSettings(RouteSettings):
    livekit_callback_sip_user: CallbackUser

    @property
    def callback_sip_uri(self) -> str:
        return f"sip:{self.livekit_callback_sip_user}@{self.livekit_sip_host}"


class CallbackSettings(CallbackRouteSettings):
    vonage_application_id: UUID
    vonage_private_key_path: Path
    phone_agent_test_handset: PhoneNumber

    @property
    def private_key_path(self) -> Path:
        if self.vonage_private_key_path.is_absolute():
            return self.vonage_private_key_path
        local = ROOT / self.vonage_private_key_path
        return local if local.exists() else REPO_ROOT / self.vonage_private_key_path


class VonageAccountSettings(InboundSettings):
    vonage_api_key: str
    vonage_api_secret: SecretStr
