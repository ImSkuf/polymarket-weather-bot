from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timezone
import logging
import requests
import numpy as np

log = logging.getLogger(__name__)


@dataclass
class WeatherStation:
    name: str
    latitude: float
    longitude: float
    timezone: str = "auto"


@dataclass
class TemperatureForecast:
    station: WeatherStation
    target_date: str
    forecast_hour: int
    mean_temperature: float
    std_dev: float
    source: str
    fetched_at: datetime


STATIONS: Dict[str, WeatherStation] = {
    "incheon": WeatherStation(
        name="Incheon Int Airport",
        latitude=37.4602,
        longitude=126.4407,
        timezone="Asia/Seoul",
    ),
    "jfk": WeatherStation(
        name="JFK Airport",
        latitude=40.6413,
        longitude=-73.7781,
        timezone="America/New_York",
    ),
    "lhr": WeatherStation(
        name="Heathrow Airport",
        latitude=51.4700,
        longitude=-0.4543,
        timezone="Europe/London",
    ),
    "sfo": WeatherStation(
        name="San Francisco Int Airport",
        latitude=37.6213,
        longitude=-122.3790,
        timezone="America/Los_Angeles",
    ),
    "narita": WeatherStation(
        name="Narita Int Airport",
        latitude=35.7647,
        longitude=140.3864,
        timezone="Asia/Tokyo",
    ),
}


def parse_market_question_for_station(question: str) -> Optional[WeatherStation]:
    q = question.lower()
    if "incheon" in q or "seoul" in q:
        return STATIONS["incheon"]
    if "jfk" in q or "new york" in q:
        return STATIONS["jfk"]
    if "heathrow" in q or "london" in q:
        return STATIONS["lhr"]
    if "sfo" in q or "san francisco" in q:
        return STATIONS["sfo"]
    if "narita" in q or "tokyo" in q:
        return STATIONS["narita"]
    return None


class WeatherFetcher:
    def __init__(self, base_url: str = "https://api.open-meteo.com/v1"):
        self.base_url = base_url
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "polymarket-weather-bot/0.1"})

    def fetch_forecast(
        self,
        station: WeatherStation,
        forecast_days: int = 3,
    ) -> Optional[List[TemperatureForecast]]:
        params = {
            "latitude": station.latitude,
            "longitude": station.longitude,
            "hourly": "temperature_2m",
            "timezone": station.timezone,
            "forecast_days": forecast_days,
            "models": "gfs_seamless",
        }

        try:
            resp = self.session.get(
                f"{self.base_url}/forecast",
                params=params,
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as e:
            log.error("Open-Meteo request failed for %s: %s", station.name, e)
            return None
        except ValueError as e:
            log.error("Invalid JSON from Open-Meteo for %s: %s", station.name, e)
            return None

        hourly = data.get("hourly")
        if not hourly:
            log.warning("No hourly data in Open-Meteo response for %s", station.name)
            return None

        times = hourly.get("time", [])
        temps = hourly.get("temperature_2m", [])

        if not times or not temps:
            log.warning("Empty time/temperature arrays for %s", station.name)
            return None

        now = datetime.now(timezone.utc)
        forecasts: List[TemperatureForecast] = []

        for t_str, temp in zip(times, temps):
            if temp is None:
                continue

            try:
                dt = datetime.fromisoformat(t_str)
            except ValueError:
                continue

            target_date = dt.strftime("%Y-%m-%d")
            forecast_hour = dt.hour

            std_dev = self._estimate_std_dev(forecast_hour, station)

            forecasts.append(
                TemperatureForecast(
                    station=station,
                    target_date=target_date,
                    forecast_hour=forecast_hour,
                    mean_temperature=float(temp),
                    std_dev=std_dev,
                    source="gfs_seamless",
                    fetched_at=now,
                )
            )

        return forecasts

    def _estimate_std_dev(self, hour: int, station: WeatherStation) -> float:
        lead_time_hours = (hour - datetime.now(timezone.utc).hour) % 24
        if lead_time_hours < 6:
            return 1.0
        elif lead_time_hours < 24:
            return 1.5
        elif lead_time_hours < 48:
            return 2.0
        else:
            return 2.5

    def probability_of_bin(
        self,
        forecast: TemperatureForecast,
        bin_low: float,
        bin_high: float,
    ) -> float:
        mu = forecast.mean_temperature
        sigma = forecast.std_dev
        if sigma <= 0:
            return 1.0 if bin_low <= mu <= bin_high else 0.0
        cdf_high = 0.5 * (1 + np.math.erf((bin_high - mu) / (sigma * np.sqrt(2))))
        cdf_low = 0.5 * (1 + np.math.erf((bin_low - mu) / (sigma * np.sqrt(2))))
        return max(0.0, cdf_high - cdf_low)
