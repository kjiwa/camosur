"""Weather activity (`!weather <location>`) backed by Open-Meteo."""

from brain.weather.activity import WEATHER
from brain.weather.client import clear_cache

__all__ = ["WEATHER", "clear_cache"]
