from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timezone
import logging
import math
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
    # Asia
    "incheon": WeatherStation(name="Incheon Int Airport", latitude=37.4602, longitude=126.4407, timezone="Asia/Seoul"),
    "narita": WeatherStation(name="Narita Int Airport", latitude=35.7647, longitude=140.3864, timezone="Asia/Tokyo"),
    "singapore": WeatherStation(name="Singapore Changi Airport", latitude=1.3644, longitude=103.9915, timezone="Asia/Singapore"),
    "hongkong": WeatherStation(name="Hong Kong Int Airport", latitude=22.3080, longitude=113.9185, timezone="Asia/Hong_Kong"),
    "shanghai": WeatherStation(name="Shanghai Pudong Airport", latitude=31.1443, longitude=121.8083, timezone="Asia/Shanghai"),
    "dubai": WeatherStation(name="Dubai Int Airport", latitude=25.2532, longitude=55.3657, timezone="Asia/Dubai"),
    "bangkok": WeatherStation(name="Suvarnabhumi Airport", latitude=13.6811, longitude=100.7470, timezone="Asia/Bangkok"),
    "mumbai": WeatherStation(name="Chhatrapati Shivaji Airport", latitude=19.0898, longitude=72.8680, timezone="Asia/Kolkata"),
    "beijing": WeatherStation(name="Beijing Capital Int Airport", latitude=40.0799, longitude=116.6031, timezone="Asia/Shanghai"),
    "delhi": WeatherStation(name="Indira Gandhi Int Airport", latitude=28.5562, longitude=77.1000, timezone="Asia/Kolkata"),

    # Europe
    "lhr": WeatherStation(name="Heathrow Airport", latitude=51.4700, longitude=-0.4543, timezone="Europe/London"),
    "cdg": WeatherStation(name="Paris Charles de Gaulle", latitude=49.0097, longitude=2.5479, timezone="Europe/Paris"),
    "berlin": WeatherStation(name="Berlin Brandenburg Airport", latitude=52.3667, longitude=13.5033, timezone="Europe/Berlin"),
    "madrid": WeatherStation(name="Madrid Barajas Airport", latitude=40.4983, longitude=-3.5676, timezone="Europe/Madrid"),
    "rome": WeatherStation(name="Rome Fiumicino Airport", latitude=41.8003, longitude=12.2389, timezone="Europe/Rome"),
    "ams": WeatherStation(name="Amsterdam Schiphol Airport", latitude=52.3105, longitude=4.7683, timezone="Europe/Amsterdam"),
    "moscow": WeatherStation(name="Sheremetyevo Airport", latitude=55.9726, longitude=37.4146, timezone="Europe/Moscow"),
    "stockholm": WeatherStation(name="Stockholm Arlanda Airport", latitude=59.6498, longitude=17.9237, timezone="Europe/Stockholm"),
    "frankfurt": WeatherStation(name="Frankfurt Airport", latitude=50.0333, longitude=8.5706, timezone="Europe/Berlin"),
    "reykjavik": WeatherStation(name="Keflavik Airport", latitude=63.9850, longitude=-22.6056, timezone="Atlantic/Reykjavik"),

    # North America
    "jfk": WeatherStation(name="JFK Airport", latitude=40.6413, longitude=-73.7781, timezone="America/New_York"),
    "sfo": WeatherStation(name="San Francisco Int Airport", latitude=37.6213, longitude=-122.3790, timezone="America/Los_Angeles"),
    "ord": WeatherStation(name="Chicago O'Hare Airport", latitude=41.9742, longitude=-87.9073, timezone="America/Chicago"),
    "mia": WeatherStation(name="Miami Int Airport", latitude=25.7933, longitude=-80.2906, timezone="America/New_York"),
    "yyz": WeatherStation(name="Toronto Pearson Airport", latitude=43.6777, longitude=-79.6248, timezone="America/Toronto"),
    "yvr": WeatherStation(name="Vancouver Int Airport", latitude=49.1967, longitude=-123.1815, timezone="America/Vancouver"),
    "mexico": WeatherStation(name="Mexico City Int Airport", latitude=19.4361, longitude=-99.0719, timezone="America/Mexico_City"),
    "dfw": WeatherStation(name="Dallas/Fort Worth Airport", latitude=32.8998, longitude=-97.0403, timezone="America/Chicago"),
    "denver": WeatherStation(name="Denver Int Airport", latitude=39.8561, longitude=-104.6737, timezone="America/Denver"),
    "honolulu": WeatherStation(name="Honolulu Int Airport", latitude=21.3187, longitude=-157.9224, timezone="Pacific/Honolulu"),

    # South America
    "gru": WeatherStation(name="Sao Paulo Guarulhos Airport", latitude=-23.4356, longitude=-46.4731, timezone="America/Sao_Paulo"),
    "eze": WeatherStation(name="Buenos Aires Ezeiza Airport", latitude=-34.8222, longitude=-58.5358, timezone="America/Argentina/Buenos_Aires"),
    "scl": WeatherStation(name="Santiago Arturo Benitez Airport", latitude=-33.3930, longitude=-70.7858, timezone="America/Santiago"),

    # Australia / Oceania
    "syd": WeatherStation(name="Sydney Kingsford Smith Airport", latitude=-33.9399, longitude=151.1753, timezone="Australia/Sydney"),
    "mel": WeatherStation(name="Melbourne Tullamarine Airport", latitude=-37.6733, longitude=144.8433, timezone="Australia/Melbourne"),

    # Africa
    "cairo": WeatherStation(name="Cairo Int Airport", latitude=30.1219, longitude=31.4056, timezone="Africa/Cairo"),
    "cpt": WeatherStation(name="Cape Town Int Airport", latitude=-33.9648, longitude=18.6017, timezone="Africa/Johannesburg"),
}


def parse_market_question_for_station(question: str) -> Optional[WeatherStation]:
    q = question.lower()
    # Asia
    if "incheon" in q or "seoul" in q: return STATIONS["incheon"]
    if "narita" in q or "tokyo" in q: return STATIONS["narita"]
    if "changi" in q or "singapore" in q: return STATIONS["singapore"]
    if "hong kong" in q or "chek lap kok" in q: return STATIONS["hongkong"]
    if "pudong" in q or "shanghai" in q: return STATIONS["shanghai"]
    if "dubai" in q or "dxb" in q: return STATIONS["dubai"]
    if "suvarnabhumi" in q or "bangkok" in q: return STATIONS["bangkok"]
    if "mumbai" in q or "bombay" in q: return STATIONS["mumbai"]
    if "beijing" in q or "capital" in q: return STATIONS["beijing"]
    if "delhi" in q or "indira gandhi" in q: return STATIONS["delhi"]
    # Europe
    if "heathrow" in q or "london" in q or "lhr" in q: return STATIONS["lhr"]
    if "charles de gaulle" in q or "paris" in q or "cdg" in q: return STATIONS["cdg"]
    if "berlin" in q or "brandenburg" in q: return STATIONS["berlin"]
    if "barajas" in q or "madrid" in q: return STATIONS["madrid"]
    if "fiumicino" in q or "rome" in q: return STATIONS["rome"]
    if "schiphol" in q or "amsterdam" in q: return STATIONS["ams"]
    if "sheremetyevo" in q or "moscow" in q: return STATIONS["moscow"]
    if "arlanda" in q or "stockholm" in q: return STATIONS["stockholm"]
    if "frankfurt" in q or "fra" in q: return STATIONS["frankfurt"]
    if "keflavik" in q or "reykjavik" in q: return STATIONS["reykjavik"]
    # North America
    if "jfk" in q or ("new york" in q and "airport" in q): return STATIONS["jfk"]
    if "sfo" in q or "san francisco" in q: return STATIONS["sfo"]
    if "o'hare" in q or "chicago" in q or "ord" in q: return STATIONS["ord"]
    if "miami" in q or "mia" in q: return STATIONS["mia"]
    if "toronto" in q or "pearson" in q or "yyz" in q: return STATIONS["yyz"]
    if "vancouver" in q or "yvr" in q: return STATIONS["yvr"]
    if "mexico city" in q or "benito juarez" in q: return STATIONS["mexico"]
    if "dallas" in q or ("fort worth" in q) or "dfw" in q: return STATIONS["dfw"]
    if "denver" in q or "dia" in q: return STATIONS["denver"]
    if "honolulu" in q or "hnl" in q: return STATIONS["honolulu"]
    # South America
    if "guarulhos" in q or "sao paulo" in q or "gru" in q: return STATIONS["gru"]
    if "ezeiza" in q or "buenos aires" in q or "eze" in q: return STATIONS["eze"]
    if "arturo benitez" in q or "santiago" in q or "scl" in q: return STATIONS["scl"]
    # Australia
    if "kingsford smith" in q or "sydney" in q or "syd" in q: return STATIONS["syd"]
    if "tullamarine" in q or "melbourne" in q or "mel" in q: return STATIONS["mel"]
    # Africa
    if "cairo" in q: return STATIONS["cairo"]
    if "cape town" in q or "cpt" in q: return STATIONS["cpt"]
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
        cdf_high = 0.5 * (1 + math.erf((bin_high - mu) / (sigma * math.sqrt(2))))
        cdf_low = 0.5 * (1 + math.erf((bin_low - mu) / (sigma * math.sqrt(2))))
        return max(0.0, cdf_high - cdf_low)
