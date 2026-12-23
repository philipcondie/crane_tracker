import pytest
from pydantic import ValidationError

from app.core.config import Settings

BASE_SETTINGS = {
    "database_url": "postgresql+psycopg://localhost/crane_spotter",
    "cors_origins": [],
    "ip_hash_salt": "test-salt",
}
R2_SETTINGS = {
    "r2_endpoint_url": "https://account.r2.cloudflarestorage.com",
    "r2_access_key_id": "access-key",
    "r2_secret_access_key": "secret-key",
    "r2_bucket_name": "crane-photos",
    "r2_public_base_url": "https://photos.example.com",
}


def test_development_allows_unconfigured_r2():
    settings = Settings(
        **BASE_SETTINGS,
        environment="development",
        _env_file=None,
    )

    assert settings.r2_bucket_name is None


def test_development_rejects_partial_r2_configuration():
    with pytest.raises(ValidationError, match="complete R2 configuration"):
        Settings(
            **BASE_SETTINGS,
            environment="development",
            r2_bucket_name="crane-photos",
            _env_file=None,
        )


def test_development_accepts_complete_r2_configuration():
    settings = Settings(
        **BASE_SETTINGS,
        **R2_SETTINGS,
        environment="development",
        _env_file=None,
    )

    assert settings.r2_bucket_name == "crane-photos"


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_deployed_environments_require_complete_r2_configuration(environment):
    with pytest.raises(ValidationError, match="complete R2 configuration"):
        Settings(
            **BASE_SETTINGS,
            environment=environment,
            _env_file=None,
        )


@pytest.mark.parametrize(
    "setting_name",
    ["r2_endpoint_url", "r2_public_base_url"],
)
@pytest.mark.parametrize(
    "malformed_value",
    ["not a url", "account.r2.cloudflarestorage.com", "ftp://photos.example.com"],
)
def test_r2_configuration_rejects_malformed_urls(setting_name, malformed_value):
    r2_settings = {**R2_SETTINGS, setting_name: malformed_value}

    with pytest.raises(ValidationError, match="absolute http\\(s\\) URLs"):
        Settings(
            **BASE_SETTINGS,
            **r2_settings,
            environment="production",
            _env_file=None,
        )


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_deployed_environments_accept_complete_r2_configuration(environment):
    settings = Settings(
        **BASE_SETTINGS,
        **R2_SETTINGS,
        environment=environment,
        _env_file=None,
    )

    assert settings.r2_bucket_name == "crane-photos"


@pytest.mark.parametrize(
    "field",
    [name for name in Settings.model_fields if name.endswith("_rate_limit")],
)
@pytest.mark.parametrize("value", ["5/hr", "", "five/hour"])
def test_invalid_rate_limits_are_rejected(field, value):
    with pytest.raises(ValidationError, match="use a format such as 5/hour") as exc:
        Settings(
            **BASE_SETTINGS,
            environment="development",
            _env_file=None,
            **{field: value},
        )
    assert exc.value.errors()[0]["loc"] == (field,)


@pytest.mark.parametrize("value", ["5/hour", "10 per minute", "5/minute;20/hour"])
def test_valid_rate_limits_are_accepted(value):
    settings = Settings(
        **BASE_SETTINGS,
        environment="development",
        _env_file=None,
        create_rate_limit=value,
    )

    assert settings.create_rate_limit == value
