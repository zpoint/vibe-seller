from pydantic import BaseModel, ConfigDict


class StoreCreate(BaseModel):
    name: str
    browser_backend: str = 'chrome'
    browser_config: dict = {}
    ziniao_account_id: str | None = None
    browser_oauth: str | None = None
    platforms: list[str] = []
    countries: list[str] = []
    platform_countries: dict[str, list[str]] = {}


class StoreUpdate(BaseModel):
    name: str | None = None
    browser_config: dict | None = None
    platforms: list[str] | None = None
    countries: list[str] | None = None
    platform_countries: dict[str, list[str]] | None = None


class StoreResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    # The store's folder name (``stores/<slug>/``). Fixed at creation;
    # a rename keeps it. See app/store_slugs.py.
    slug: str
    browser_backend: str
    browser_config: dict
    ziniao_account_id: str | None
    browser_oauth: str | None
    platforms: list[str]
    countries: list[str]
    platform_countries: dict[str, list[str]]
    #: Whether at least one marketplace of the store holds an Amazon Ads
    #: authorization with the ads service (written only by the store
    #: sync, app/ads_client.py). The UI shows the ads workspace entry
    #: while any store is authorized.
    ads_authorized: bool
    created_at: str
    updated_at: str
