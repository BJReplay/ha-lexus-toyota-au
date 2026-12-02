"""Brand-specific configuration for Toyota and Lexus Connected AU."""

from __future__ import annotations

from dataclasses import dataclass

BRAND_LEXUS = "lexus"
BRAND_TOYOTA = "toyota"
DEFAULT_BRAND = BRAND_LEXUS


@dataclass(frozen=True, slots=True)
class BrandProfile:
    key: str
    name: str
    auth_base_url: str
    openidm_base_url: str
    app_brand_header: str
    brand_header: str


BRAND_PROFILES = {
    BRAND_LEXUS: BrandProfile(
        key=BRAND_LEXUS,
        name="Lexus",
        auth_base_url="https://login.lexusdriverslogin.com.au",
        openidm_base_url="https://login.lexusdriverslogin.com.au",
        app_brand_header="L",
        brand_header="L",
    ),
    BRAND_TOYOTA: BrandProfile(
        key=BRAND_TOYOTA,
        name="Toyota",
        auth_base_url="https://login.toyotadriverslogin.com.au",
        openidm_base_url="https://openidm.toyotadriverslogin.com.au",
        app_brand_header="T",
        brand_header="T",
    ),
}


def get_brand_profile(brand: str) -> BrandProfile:
    """Return the configuration for a supported vehicle brand."""
    try:
        return BRAND_PROFILES[brand]
    except KeyError as err:
        raise ValueError(f"Unsupported connected-car brand: {brand}") from err
