"""Settings, read from the environment."""

import os
from dataclasses import dataclass


class ConfigError(Exception):
    """A required setting is missing or malformed."""


@dataclass(frozen=True)
class Config:
    prowlarr_url: str
    prowlarr_api_key: str
    indexer_ids: tuple
    tvdb_api_key: str
    tvdb_pin: str = ""
    api_key: str = ""

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env

        def required(name):
            value = env.get(name, "").strip()
            if not value:
                raise ConfigError(f"{name} must be set")
            return value

        raw_ids = required("PROWLARR_INDEXER_IDS")
        try:
            ids = tuple(dict.fromkeys(int(p) for p in raw_ids.split(",") if p.strip()))
        except ValueError:
            ids = ()
        if not ids or min(ids) < 1:
            # 0 is Prowlarr's "all indexers", which would include this service.
            raise ConfigError("PROWLARR_INDEXER_IDS must be a comma-separated list of indexer ids")
        return cls(
            prowlarr_url=required("PROWLARR_URL").rstrip("/"),
            prowlarr_api_key=required("PROWLARR_API_KEY"),
            indexer_ids=ids,
            tvdb_api_key=required("TVDB_API_KEY"),
            tvdb_pin=env.get("TVDB_PIN", "").strip(),
            api_key=env.get("API_KEY", "").strip(),
        )
