import json
import os
import re
import ssl
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from html import escape
from zoneinfo import ZoneInfo

import requests
from flask import Flask, jsonify, request, send_from_directory
from flask import Response
from flask_cors import CORS

try:
    import psutil
except ImportError:
    psutil = None

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

app = Flask(__name__)
CORS(app)
app.config["JSON_AS_ASCII"] = False
app.config["JSON_SORT_KEYS"] = False
try:
    # Flask 2.x
    app.json.ensure_ascii = False  # type: ignore[attr-defined]
except Exception:
    pass

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
_GEMINI_CLIENT = None

PROCESS_STARTED = time.time()
_PROJECT_DRIVE = os.path.splitdrive(os.path.abspath(__file__))[0] + os.sep
_CPU_PERCENT = None
_CPU_LOCK = threading.Lock()


def _cpu_sampler():
    global _CPU_PERCENT
    while True:
        try:
            value = round(psutil.cpu_percent(interval=1.0), 1)
            with _CPU_LOCK:
                _CPU_PERCENT = value
        except Exception:
            time.sleep(1.5)


if psutil is not None:
    try:
        _CPU_PERCENT = round(psutil.cpu_percent(interval=0.1), 1)
    except Exception:
        _CPU_PERCENT = None
    threading.Thread(target=_cpu_sampler, name="cpu-sampler", daemon=True).start()


def gemini_client():
    global _GEMINI_CLIENT
    if _GEMINI_CLIENT is not None:
        return _GEMINI_CLIENT
    if genai is None:
        return None
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    try:
        _GEMINI_CLIENT = genai.Client(api_key=api_key) if api_key else genai.Client()
    except Exception as error:
        app.logger.warning("Gemini client init failed: %s", error)
        _GEMINI_CLIENT = None
    return _GEMINI_CLIENT


def gemini_chat(system_instruction, user_message, history=None):
    client = gemini_client()
    if client is None or types is None:
        raise RuntimeError("Gemini client 未設定，請確認 GEMINI_API_KEY 環境變數")
    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        temperature=0.7,
        max_output_tokens=500,
    )
    contents = []
    for turn in history or []:
        text = str(turn.get("content") or "").strip()
        if not text:
            continue
        role = "user" if turn.get("role") == "user" else "model"
        contents.append(types.Content(role=role, parts=[types.Part(text=text)]))
    contents.append(types.Content(role="user", parts=[types.Part(text=user_message)]))
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=contents,
        config=config,
    )
    return str(getattr(response, "text", "") or "").strip()


OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "")
_OLLAMA_MODEL_CACHE = None

try:
    TAIPEI_TZ = ZoneInfo("Asia/Taipei")
except Exception:
    TAIPEI_TZ = timezone(timedelta(hours=8))

CACHE_TTL = 600
_ENVIRONMENT_CACHE = {}
_CACHE_LOCK = threading.Lock()
_CALENDAR_ITEMS = []
_CALENDAR_LOCK = threading.Lock()
CALENDAR_CATEGORIES = ("工作", "會議", "健康", "課業", "生活", "系統")

CITY_COORDINATES = {
    "Taipei": {"name": "臺北市", "lat": 25.0330, "lon": 121.5654},
    "NewTaipei": {"name": "新北市", "lat": 25.0169, "lon": 121.4627},
    "Taoyuan": {"name": "桃園市", "lat": 24.9936, "lon": 121.3009},
    "Taichung": {"name": "臺中市", "lat": 24.1477, "lon": 120.6736},
    "Tainan": {"name": "臺南市", "lat": 22.9997, "lon": 120.2270},
    "Kaohsiung": {"name": "高雄市", "lat": 22.6273, "lon": 120.3014},
    "Hsinchu": {"name": "新竹市", "lat": 24.8138, "lon": 120.9675},
    "Keelung": {"name": "基隆市", "lat": 25.1264, "lon": 121.7419},
    "Yilan": {"name": "宜蘭縣", "lat": 24.7570, "lon": 121.7530},
    "Hualien": {"name": "花蓮縣", "lat": 23.9871, "lon": 121.6015},
    "Taitung": {"name": "臺東縣", "lat": 22.7512, "lon": 121.1443},
    "Miaoli": {"name": "苗栗縣", "lat": 24.5602, "lon": 120.8622},
    "Changhua": {"name": "彰化縣", "lat": 24.0518, "lon": 120.5161},
    "Nantou": {"name": "南投縣", "lat": 23.8304, "lon": 120.9726},
    "Yunlin": {"name": "雲林縣", "lat": 23.7085, "lon": 120.4064},
    "Chiayi": {"name": "嘉義市", "lat": 23.4801, "lon": 120.4491},
    "Pingtung": {"name": "屏東縣", "lat": 22.3070, "lon": 120.5266},
    "Penghu": {"name": "澎湖縣", "lat": 23.5715, "lon": 119.5686},
    "Kinmen": {"name": "金門縣", "lat": 24.4366, "lon": 118.3236},
    "Lienjiang": {"name": "連江縣", "lat": 26.1593, "lon": 119.9489},
}

WEATHER_CODES = {
    0: ("晴朗", "sun"),
    1: ("大致晴朗", "sun-cloud"),
    2: ("局部多雲", "sun-cloud"),
    3: ("陰時多雲", "cloud"),
    45: ("有霧", "fog"),
    48: ("霧淞", "fog"),
    51: ("微雨", "rain"),
    53: ("細雨", "rain"),
    55: ("綿密細雨", "rain"),
    56: ("凍雨", "rain"),
    57: ("凍雨", "rain"),
    61: ("小雨", "rain"),
    63: ("中雨", "rain"),
    65: ("大雨", "rain"),
    66: ("凍雨", "rain"),
    67: ("凍雨", "rain"),
    71: ("小雪", "snow"),
    73: ("中雪", "snow"),
    75: ("大雪", "snow"),
    77: ("雪粒", "snow"),
    80: ("陣雨", "rain"),
    81: ("陣雨", "rain"),
    82: ("強陣雨", "rain"),
    85: ("陣雪", "snow"),
    86: ("強陣雪", "snow"),
    95: ("雷雨", "storm"),
    96: ("雷雨伴冰雹", "storm"),
    99: ("強雷雨伴冰雹", "storm"),
}

AQI_LEVELS = [
    (50, "良好", "#5fcfa5", "空氣清新，適合戶外活動。"),
    (100, "普通", "#e3bd66", "敏感族群留意呼吸道不適。"),
    (150, "對敏感族群不健康", "#e99a4e", "建議減少長時間戶外劇烈活動。"),
    (200, "不健康", "#e0695c", "外出建議配戴口罩。"),
    (300, "非常不健康", "#b56bb0", "盡量留在室內並關閉門窗。"),
    (10**9, "危害", "#8d4f5c", "避免外出，注意官方的空污警報。"),
]

UV_LEVELS = [
    (3, "低量", "#6fd6d0", "紫外線微弱，一般防曬即可。"),
    (6, "中等", "#e3bd66", "建議塗抹防曬並配戴帽子。"),
    (8, "高量", "#e99a4e", "請使用防曬、遮陽傘與太陽眼鏡。"),
    (11, "很高", "#e0695c", "避免在上午十點至下午三點長時間曝曬。"),
    (10**9, "危險", "#b56bb0", "務必完整防曬，盡量待在室內。"),
]

FORECAST_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat}&longitude={lon}"
    "&current=temperature_2m,relative_humidity_2m,apparent_temperature,"
    "is_day,precipitation,weather_code,wind_speed_10m,wind_gusts_10m"
    "&hourly=temperature_2m,precipitation_probability,weather_code,uv_index,wind_gusts_10m"
    "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
    "sunrise,sunset,weather_code"
    "&timezone=Asia%2FTaipei&forecast_days=2"
)

AIR_URL = (
    "https://air-quality-api.open-meteo.com/v1/air-quality"
    "?latitude={lat}&longitude={lon}"
    "&current=us_aqi,pm2_5,pm10,ozone,nitrogen_dioxide"
    "&hourly=us_aqi,pm2_5"
    "&timezone=Asia%2FTaipei&forecast_days=2"
)

MET_NO_URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat}&lon={lon}"
MOENV_AQI_URL = (
    "https://data.moenv.gov.tw/api/v2/aqx_p_432"
    "?api_key=e8dd42e6-9b8b-43f8-991e-b3dee723a52d&limit=100&format=JSON"
)
WAQI_GEO_URL = "https://api.waqi.info/feed/geo:{lat};{lon}/?token=demo"
_MOENV_CACHE = {"at": 0.0, "records": []}


def _fetch_json_loose(url, timeout=8):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": "ModernMagicMirror/1.0"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _is_num(val):
    try:
        float(val)
        return True
    except (TypeError, ValueError):
        return False


def _fetch_taiwan_aqi(city_name, lat=None, lon=None):
    now = time.monotonic()
    with _CACHE_LOCK:
        records = list(_MOENV_CACHE["records"])
        fresh = bool(records) and (now - _MOENV_CACHE["at"] < CACHE_TTL)
    if not fresh:
        try:
            data = _fetch_json_loose(MOENV_AQI_URL)
            records = data.get("records") or []
            if records:
                with _CACHE_LOCK:
                    _MOENV_CACHE["at"] = now
                    _MOENV_CACHE["records"] = records
        except Exception as error:
            app.logger.warning("MOENV AQI fetch failed: %s", error)

    target = city_name.replace("臺", "台")
    matched = []
    for r in records:
        county = str(r.get("County") or r.get("county") or "").replace("臺", "台")
        aqi_raw = r.get("AQI") or r.get("aqi")
        if county == target and _is_num(aqi_raw) and float(aqi_raw) > 0:
            matched.append(r)

    if matched:
        def _avg_col(keys, default):
            vals = []
            for r in matched:
                for k in keys:
                    if _is_num(r.get(k)) and float(r[k]) >= 0:
                        vals.append(float(r[k]))
                        break
            return round(sum(vals) / len(vals), 1) if vals else default

        return {
            "aqi": _avg_col(["AQI", "aqi"], 38.0),
            "pm25": _avg_col(["PM2.5", "pm2.5"], 12.0),
            "pm10": _avg_col(["PM10", "pm10"], 24.0),
            "ozone": _avg_col(["O3", "o3"], 35.0),
            "no2": _avg_col(["NO2", "no2"], 10.0),
        }

    if lat is not None and lon is not None:
        try:
            air = fetch_json(AIR_URL.format(lat=lat, lon=lon))
            cur = air.get("current") or {}
            if _is_num(cur.get("us_aqi")):
                return {
                    "aqi": number(cur.get("us_aqi"), 38.0),
                    "pm25": number(cur.get("pm2_5"), 12.0),
                    "pm10": number(cur.get("pm10"), 24.0),
                    "ozone": number(cur.get("ozone"), 35.0),
                    "no2": number(cur.get("nitrogen_dioxide"), 10.0),
                }
        except Exception as error:
            app.logger.warning("Open-Meteo AQI fallback failed: %s", error)
    return None


def _estimate_uv(dt, lat, cloud_cover=50.0, is_rain=False):
    import math
    if not (6 <= dt.hour < 18):
        return 0.0
    solar_progress = math.sin(math.pi * (dt.hour + dt.minute / 60.0 - 6.0) / 12.0)
    lat_factor = max(0.75, 1.15 - (lat - 22.0) * 0.05)
    clear_sky_uv = 9.5 * lat_factor * max(0.0, solar_progress)
    cloud_factor = 0.45 if is_rain else max(0.35, 1.0 - (number(cloud_cover, 50.0) / 100.0) * 0.55)
    return round(clear_sky_uv * cloud_factor, 1)


MET_SYMBOL_MAP = {
    "clearsky": (0, "晴朗", "sun"),
    "fair": (1, "大致晴朗", "sun-cloud"),
    "partlycloudy": (2, "局部多雲", "sun-cloud"),
    "cloudy": (3, "陰時多雲", "cloud"),
    "fog": (45, "有霧", "fog"),
    "lightrain": (61, "小雨", "rain"),
    "rain": (63, "中雨", "rain"),
    "heavyrain": (65, "大雨", "rain"),
    "lightrainshowers": (80, "陣雨", "rain"),
    "rainshowers": (81, "陣雨", "rain"),
    "heavyrainshowers": (82, "強陣雨", "rain"),
    "rainandthunder": (95, "雷雨", "storm"),
    "heavyrainandthunder": (95, "雷雨", "storm"),
}


def fetch_json(url, headers=None):
    req_headers = {"User-Agent": "ModernMagicMirror/1.0 (github.com/znn-07/modern-magic-mirror)"}
    if headers:
        req_headers.update(headers)
    response = requests.get(url, timeout=10, headers=req_headers)
    response.raise_for_status()
    return response.json()


def ollama_model():
    global _OLLAMA_MODEL_CACHE
    if _OLLAMA_MODEL_CACHE:
        return _OLLAMA_MODEL_CACHE
    if OLLAMA_MODEL:
        _OLLAMA_MODEL_CACHE = OLLAMA_MODEL
        return _OLLAMA_MODEL_CACHE
    try:
        response = requests.get(f"{OLLAMA_URL}/api/tags", timeout=2)
        response.raise_for_status()
        for item in response.json().get("models") or []:
            name = item.get("name")
            if not name:
                continue
            capabilities = item.get("capabilities") or []
            looks_embedding = "embed" in name.lower() or "bge" in name.lower()
            if capabilities:
                if "chat" in capabilities:
                    _OLLAMA_MODEL_CACHE = name
                    return name
            elif not looks_embedding:
                _OLLAMA_MODEL_CACHE = name
                return name
    except Exception:
        pass
    return ""


def ollama_chat(system_prompt, user_message, history=None, timeout=(2, 35)):
    model = ollama_model()
    if not model:
        raise RuntimeError("Ollama 沒有可用的對話模型，請先 ollama pull 一個 chat 模型")
    messages = [{"role": "system", "content": system_prompt}]
    for turn in history or []:
        content = str(turn.get("content") or "").strip()
        if not content:
            continue
        role = "assistant" if turn.get("role") == "assistant" else "user"
        messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_message})
    payload = {
        "model": model,
        "stream": False,
        "messages": messages,
        "options": {"temperature": 0.7, "num_predict": 160},
    }
    response = requests.post(f"{OLLAMA_URL}/api/chat", json=payload, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    return str((data.get("message") or {}).get("content") or "").strip()


def normalize_history(history, message, limit=12):
    turns = []
    if isinstance(history, list):
        for item in history:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "").strip()
            if role not in ("user", "assistant") or not content:
                continue
            turns.append({"role": role, "content": content[:2000]})
    if turns and turns[-1]["role"] == "user" and turns[-1]["content"].strip() == (message or "").strip():
        turns.pop()
    return turns[-limit:]


def number(value, default=0):
    if value is None or value == "":
        return default
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return default


def speech_number(value):
    numeric = number(value)
    return int(numeric) if numeric.is_integer() else numeric


def weather_info(code, is_day=True):
    label, icon = WEATHER_CODES.get(int(code or 0), ("多雲", "cloud"))
    if not is_day and icon in ("sun", "sun-cloud"):
        icon = "moon"
        label = "夜間晴朗" if int(code or 0) == 0 else "夜間多雲"
    return {"label": label, "icon": icon}


def level_for(value, levels):
    numeric = number(value)
    for limit, label, color, advice in levels:
        if numeric <= limit:
            return {"value": numeric, "label": label, "color": color, "advice": advice}
    _, label, color, advice = levels[-1]
    return {"value": numeric, "label": label, "color": color, "advice": advice}


def normalize_city(city_key):
    key = str(city_key or "").strip()
    if key in CITY_COORDINATES:
        return key
    normalized = key.replace("臺", "台")
    for candidate, info in CITY_COORDINATES.items():
        name = info["name"].replace("臺", "台")
        if normalized in (name, name.rstrip("市縣")):
            return candidate
    return "Taipei"


def _pick(values, index, default=None):
    if isinstance(values, list) and 0 <= index < len(values):
        return values[index]
    return default


def _hour_now_index(times):
    now = datetime.now(TAIPEI_TZ)
    hour_key = now.strftime("%Y-%m-%dT%H")
    for index, value in enumerate(times):
        if str(value).startswith(hour_key):
            return index
    rounded = now.replace(minute=0, second=0, microsecond=0)
    for index, value in enumerate(times):
        try:
            moment = datetime.fromisoformat(str(value)).replace(tzinfo=TAIPEI_TZ)
        except ValueError:
            continue
        if moment >= rounded:
            return index
    return 0


def _peak(sequence, times, start, end):
    best_value = None
    best_time = ""
    for index in range(start, min(end, len(sequence or []), len(times or []))):
        value = number(_pick(sequence, index))
        if best_value is None or value > best_value:
            best_value = value
            best_time = str(times[index])[11:16]
    return (best_value if best_value is not None else 0), (best_time or "--:--")


def _met_symbol_info(symbol_code, is_day=True):
    base = str(symbol_code or "partlycloudy").split("_")[0]
    code, label, icon = MET_SYMBOL_MAP.get(base, (2, "局部多雲", "sun-cloud"))
    if not is_day and icon in ("sun", "sun-cloud"):
        icon = "moon"
        label = "夜間晴朗" if code == 0 else "夜間多雲"
    return code, {"label": label, "icon": icon}


def _build_from_met_no(key, city):
    raw = fetch_json(MET_NO_URL.format(lat=city["lat"], lon=city["lon"]))
    series = ((raw.get("properties") or {}).get("timeseries")) or []
    if not series:
        raise RuntimeError("MET Norway 回傳空資料")

    now = datetime.now(TAIPEI_TZ)
    is_day = 6 <= now.hour < 18
    first = series[0]
    inst = ((first.get("data") or {}).get("instant") or {}).get("details") or {}
    next1 = ((first.get("data") or {}).get("next_1_hours")) or {}
    next6 = ((first.get("data") or {}).get("next_6_hours")) or {}
    symbol = (next1.get("summary") or next6.get("summary") or {}).get("symbol_code", "partlycloudy")
    _, weather = _met_symbol_info(symbol, is_day)

    temp = number(inst.get("air_temperature"), 22.0)
    humidity = number(inst.get("relative_humidity"), 65.0)
    cloud_cover = number(inst.get("cloud_area_fraction"), 50.0)
    wind_ms = number(inst.get("wind_speed"), 2.0)
    wind_kmh = round(wind_ms * 3.6, 1)
    gust_kmh = round(number(inst.get("wind_speed_of_gust"), wind_ms * 1.4) * 3.6, 1)
    precip = number(((next1.get("details") or {}).get("precipitation_amount")), 0.0)

    raw_uv = inst.get("ultraviolet_index_clear_sky")
    uv_val = number(raw_uv) if raw_uv is not None else _estimate_uv(
        now, city["lat"], cloud_cover, weather["icon"] in ("rain", "storm")
    )

    air_real = _fetch_taiwan_aqi(city["name"], city["lat"], city["lon"]) or {
        "aqi": 38, "pm25": 11.0, "pm10": 22.0, "ozone": 35.0, "no2": 12.0
    }
    aqi_val = air_real["aqi"]

    hourly = []
    temps_24 = []
    rain_peak = 0.0
    rain_peak_time = "--:--"
    gust_peak = gust_kmh
    gust_peak_time = now.strftime("%H:00")

    for entry in series[:24]:
        ts_str = entry.get("time") or ""
        try:
            dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00")).astimezone(TAIPEI_TZ)
        except Exception:
            continue
        det = ((entry.get("data") or {}).get("instant") or {}).get("details") or {}
        n1 = ((entry.get("data") or {}).get("next_1_hours")) or {}
        n6 = ((entry.get("data") or {}).get("next_6_hours")) or {}
        t_val = number(det.get("air_temperature"), temp)
        temps_24.append(t_val)
        p_amt = number(((n1.get("details") or n6.get("details") or {}).get("precipitation_amount")), 0.0)
        r_prob = number(
            ((n1.get("details") or n6.get("details") or {}).get("probability_of_precipitation")),
            65.0 if p_amt > 0.2 else 15.0,
        )
        g_val = round(number(det.get("wind_speed_of_gust"), number(det.get("wind_speed"), 2.0) * 1.4) * 3.6, 1)

        if r_prob > rain_peak:
            rain_peak = r_prob
            rain_peak_time = dt.strftime("%H:%M")
        if g_val > gust_peak:
            gust_peak = g_val
            gust_peak_time = dt.strftime("%H:%M")

        if len(hourly) < 9:
            sym = (n1.get("summary") or n6.get("summary") or {}).get("symbol_code", symbol)
            w_code, h_weather = _met_symbol_info(sym, 6 <= dt.hour < 18)
            h_cloud = number(det.get("cloud_area_fraction"), cloud_cover)
            h_uv = number(det.get("ultraviolet_index_clear_sky")) if det.get("ultraviolet_index_clear_sky") is not None else _estimate_uv(
                dt, city["lat"], h_cloud, h_weather["icon"] in ("rain", "storm")
            )
            hourly.append({
                "time": dt.strftime("%H:%M"),
                "temp": t_val,
                "rain_prob": r_prob,
                "weather_code": w_code,
                "weather": h_weather,
                "uv_index": h_uv,
                "aqi": aqi_val,
                "pm25": air_real["pm25"],
                "gust": g_val,
            })

    max_t = max(temps_24) if temps_24 else round(temp + 2.5, 1)
    min_t = min(temps_24) if temps_24 else round(temp - 2.5, 1)

    return {
        "city": city["name"],
        "city_key": key,
        "updated_at": now.isoformat(timespec="minutes"),
        "current": {
            "temp": temp,
            "feels_like": round(temp - (0.5 if wind_kmh > 15 else 0.0), 1),
            "humidity": humidity,
            "precipitation": precip,
            "wind_speed": wind_kmh,
            "wind_gust": gust_kmh,
            "is_day": is_day,
            "weather_label": weather["label"],
            "weather_icon": weather["icon"],
            "uv_index": uv_val,
            "aqi": aqi_val,
            "pm25": air_real["pm25"],
            "pm10": air_real["pm10"],
            "ozone": air_real["ozone"],
            "nitrogen_dioxide": air_real["no2"],
        },
        "daily": {
            "max": max_t,
            "min": min_t,
            "rain_prob": rain_peak,
            "rain_peak": rain_peak,
            "rain_peak_time": rain_peak_time,
            "gust_peak": gust_peak,
            "gust_peak_time": gust_peak_time,
            "sunrise": "06:28",
            "sunset": "17:12",
        },
        "ratings": {
            "aqi": level_for(aqi_val, AQI_LEVELS),
            "uv": level_for(uv_val, UV_LEVELS),
        },
        "hourly": hourly,
        "source": "met.no+moenv/waqi",
    }


def build_environment(city_key="Taipei"):
    key = normalize_city(city_key)
    city = CITY_COORDINATES[key]
    try:
        return _build_from_met_no(key, city)
    except Exception as met_error:
        app.logger.warning("MET Norway failed for %s, fallback to Open-Meteo: %s", key, met_error)

    forecast = fetch_json(FORECAST_URL.format(lat=city["lat"], lon=city["lon"]))
    try:
        air = fetch_json(AIR_URL.format(lat=city["lat"], lon=city["lon"]))
    except Exception:
        air = {}

    current_raw = forecast.get("current") or {}
    hourly_raw = forecast.get("hourly") or {}
    daily_raw = forecast.get("daily") or {}
    air_current = air.get("current") or {}
    air_hourly = air.get("hourly") or {}

    times = [str(item) for item in (hourly_raw.get("time") or [])]
    index = _hour_now_index(times)

    aqi_by_time = {}
    pm_by_time = {}
    for position, stamp in enumerate(air_hourly.get("time") or []):
        stamp = str(stamp)
        aqi_by_time[stamp] = _pick(air_hourly.get("us_aqi"), position)
        pm_by_time[stamp] = _pick(air_hourly.get("pm2_5"), position)

    raw_is_day = current_raw.get("is_day")
    is_day = True if raw_is_day is None else bool(int(raw_is_day))
    weather = weather_info(current_raw.get("weather_code"), is_day)

    current = {
        "temp": number(current_raw.get("temperature_2m")),
        "feels_like": number(current_raw.get("apparent_temperature")),
        "humidity": number(current_raw.get("relative_humidity_2m")),
        "precipitation": number(current_raw.get("precipitation")),
        "wind_speed": number(current_raw.get("wind_speed_10m")),
        "wind_gust": number(current_raw.get("wind_gusts_10m")),
        "is_day": is_day,
        "weather_label": weather["label"],
        "weather_icon": weather["icon"],
        "uv_index": number(_pick(hourly_raw.get("uv_index"), index, 0)),
    }

    aqi_value = number(air_current.get("us_aqi"), None)
    if aqi_value is None:
        aqi_value = number(aqi_by_time.get(times[index]) if index < len(times) else None, 0)
    pm25 = number(air_current.get("pm2_5"), None)
    if pm25 is None:
        pm25 = number(pm_by_time.get(times[index]) if index < len(times) else None, 0)
    current.update({
        "aqi": aqi_value,
        "pm25": pm25,
        "pm10": number(air_current.get("pm10"), 0),
        "ozone": number(air_current.get("ozone"), 0),
        "nitrogen_dioxide": number(air_current.get("nitrogen_dioxide"), 0),
    })

    sunrise = str(_pick(daily_raw.get("sunrise"), 0) or "")[11:16] or "--:--"
    sunset = str(_pick(daily_raw.get("sunset"), 0) or "")[11:16] or "--:--"
    rain_peak, rain_peak_time = _peak(hourly_raw.get("precipitation_probability"), times, index, index + 24)
    gust_peak, gust_peak_time = _peak(hourly_raw.get("wind_gusts_10m"), times, index, index + 24)

    daily = {
        "max": number(_pick(daily_raw.get("temperature_2m_max"), 0)),
        "min": number(_pick(daily_raw.get("temperature_2m_min"), 0)),
        "rain_prob": number(_pick(daily_raw.get("precipitation_probability_max"), 0)),
        "rain_peak": rain_peak,
        "rain_peak_time": rain_peak_time,
        "gust_peak": gust_peak,
        "gust_peak_time": gust_peak_time,
        "sunrise": sunrise,
        "sunset": sunset,
    }

    hourly = []
    for offset in range(9):
        position = index + offset
        if position >= len(times):
            break
        stamp = times[position]
        hour_code = _pick(hourly_raw.get("weather_code"), position)
        try:
            hour_number = int(stamp[11:13])
        except (ValueError, IndexError):
            hour_number = 12
        hour_weather = weather_info(hour_code, 6 <= hour_number < 18)
        hourly.append({
            "time": stamp[11:16],
            "temp": number(_pick(hourly_raw.get("temperature_2m"), position)),
            "rain_prob": number(_pick(hourly_raw.get("precipitation_probability"), position)),
            "weather_code": int(hour_code or 0),
            "weather": hour_weather,
            "uv_index": number(_pick(hourly_raw.get("uv_index"), position)),
            "aqi": number(aqi_by_time.get(stamp)),
            "pm25": number(pm_by_time.get(stamp)),
            "gust": number(_pick(hourly_raw.get("wind_gusts_10m"), position)),
        })

    ratings = {
        "aqi": level_for(aqi_value, AQI_LEVELS),
        "uv": level_for(current["uv_index"], UV_LEVELS),
    }

    return {
        "city": city["name"],
        "city_key": key,
        "updated_at": datetime.now(TAIPEI_TZ).isoformat(timespec="minutes"),
        "current": current,
        "daily": daily,
        "ratings": ratings,
        "hourly": hourly,
        "source": "open-meteo",
    }


def cached_environment(city_key, force=False):
    key = normalize_city(city_key)
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _ENVIRONMENT_CACHE.get(key)
        if not force and cached and now - cached["at"] < CACHE_TTL:
            return cached["data"]
    try:
        data = build_environment(key)
        with _CACHE_LOCK:
            _ENVIRONMENT_CACHE[key] = {"at": time.monotonic(), "data": data}
        return data
    except Exception as error:
        with _CACHE_LOCK:
            cached = _ENVIRONMENT_CACHE.get(key)
            if cached:
                return cached["data"]
        raise error


REALTIME_VOICE = "shimmer"
VOICE_STYLE_INSTRUCTIONS = """你是『現代魔鏡』的智慧生活助理，說話風格親切、熱情、自然且有感情，就像好朋友在溫暖地跟使用者聊天一樣。

語調規範：
- 請使用富有變化且自然的語調（包含適當的停頓、高低起伏與親切的口吻），絕對不要像新聞播報員或 Siri 般平鋪直敘、機械化地念稿。
- 句子可以自然流暢，但不要用「嗨」開頭，也不要用「喲／唷／喔／哦／呀／啊」等語尾助詞結尾。
- 文字保持在 2~3 句以內，方便即時流暢地用語音播放出來。
- 使用自然繁體中文，不要使用 markdown、條列、SSML 標籤或表情符號。"""


def build_ssml(text):
    safe = escape(re.sub(r"<[^>]+>", "", text)).strip()
    safe = re.sub(r"([。！？])", r'\1<break time="420ms"/>', safe)
    safe = re.sub(r"([；，、])", r'\1<break time="220ms"/>', safe)
    return f'<speak><voice name="zh-TW">{safe}</voice></speak>'


def build_voice_context(weather_data=None, agenda=None, news=None, news_digest=None):
    weather_data = weather_data or {}
    current = weather_data.get("current") or {}
    daily = weather_data.get("daily") or {}
    ratings = weather_data.get("ratings") or {}
    aqi = ratings.get("aqi") or {}
    uv = ratings.get("uv") or {}
    all_items = (agenda or {}).get("items") or []
    today_items = [i for i in all_items if i.get("day") == "today"]
    items = (today_items or all_items)[:4]

    calendar_lines = []
    for item in items:
        label = "今天" if item.get("day") == "today" else "明天" if item.get("day") == "tomorrow" else "近期"
        calendar_lines.append(f"- {label} {item.get('time', '')} {item.get('title', '')}（{item.get('category', '生活')}）")
    if not calendar_lines:
        calendar_lines.append("- 目前沒有行程")

    digest = news_digest or {}
    if not digest:
        headlines = ((news or {}).get("items") or [])[:3]
        cat = clean_text((news or {}).get("category"), 20).lower()
        titles = [clean_text(x.get("title"), 60) for x in headlines]
        digest = {"taiwan": [], "international": [], "tech": []}
        if cat in digest:
            digest[cat] = titles
        else:
            digest["taiwan"] = titles

    def fmt(names):
        names = [clean_text(x, 60) for x in (names or []) if clean_text(x, 60)]
        return "；".join(names[:2]) if names else "目前沒有摘要"

    tw_news_titles = fmt(digest.get("taiwan"))
    intl_news_titles = fmt(digest.get("international"))
    tech_news_titles = fmt(digest.get("tech"))
    calendar_items = "\n".join(calendar_lines)

    return f"""【魔鏡即時資訊】
- 天氣：{weather_data.get('city', '未知')} {current.get('weather_label', '未知')} (氣溫 {current.get('temp', '--')}°C, 體感 {current.get('feels_like', '--')}°C)
- 紫外線/環境：UV {uv.get('value', current.get('uv_index', '--'))}（{uv.get('label', '普通')}）, AQI {aqi.get('value', current.get('aqi', '--'))}（{aqi.get('label', '普通')}）
- 今日行程：
{calendar_items}
- 最新新聞摘要：
  [台灣] {tw_news_titles}
  [國際] {intl_news_titles}
  [科技] {tech_news_titles}"""


def build_voice_instructions(weather_data=None, agenda=None, news=None, scene="home", news_digest=None):
    scene_hint = {
        "home": "以居家陪伴的口吻做溫暖摘要。",
        "commute": "以出門前提醒的口吻，重點提醒天氣與出行。",
        "outdoor": "以活潑貼心的口吻，重點提醒戶外注意事項。",
        "night": "以放鬆安定的口吻，做晚間簡短總結。"
    }.get(scene, "以自然親切的口吻做摘要。")
    digest = news_digest or news_digest_for_chat(max_items=2)
    return f"""{VOICE_STYLE_INSTRUCTIONS}

情境：{scene_hint}

{build_voice_context(weather_data, agenda, news, news_digest=digest)}

當使用者點擊播報或請你做語音摘要時，請根據以上即時資訊，用這套自然熱情的語調做簡短重點報告。"""


def clean_text(value, limit=80):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


DIALOGUE_ENDING_PARTICLES = "喲唷喔哦呀啊啦囉嘍耶餒吶嘿"


def strip_dialogue_style(text):
    cleaned = clean_text(text, 1000)
    cleaned = re.sub(r"^(嗨+|哈囉|哈啰|hi|hello)[！!，,、\s]*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        rf"[{DIALOGUE_ENDING_PARTICLES}]+\s*([！!。？?…~～]+)?\s*$",
        r"\1",
        cleaned,
    )
    cleaned = cleaned.strip()
    if cleaned and not re.search(r"[！!。？?…~～）)」』】\]]$", cleaned):
        cleaned += "。"
    return cleaned


def english_card_intent(question):
    q = question or ""
    if not re.search(r"英文|english|單字|片語|字卡|卡片|學習", q, re.IGNORECASE):
        return False
    if re.search(r"字卡|卡片|相關|近義|聯想|三個|下面", q):
        return True
    return bool(re.search(r"單字", q)) and not re.search(
        r"每日|今日|片語|例句|音標|發音|意思|翻譯|詞性|怎麼用|用法|怎麼念|怎麼唸", q
    )


def timestamp(minutes_ago=0, seconds=False):
    moment = datetime.now(TAIPEI_TZ) - timedelta(minutes=minutes_ago)
    return moment.isoformat(timespec="seconds" if seconds else "minutes")


def taipei_time_label():
    now = datetime.now(TAIPEI_TZ)
    weekday = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"][now.weekday()]
    return f"{now.strftime('%Y-%m-%d %H:%M')} {weekday}"


def seed_calendar_items():
    now = datetime.now(TAIPEI_TZ)
    today = now.date()
    tomorrow = today + timedelta(days=1)
    return [
        {"id": "cal-01", "day": "today", "date": today.isoformat(), "time": "09:30", "title": "產品週會", "category": "工作", "location": "線上會議室", "done": now.hour >= 10},
        {"id": "cal-02", "day": "today", "date": today.isoformat(), "time": "12:15", "title": "與設計師討論鏡面排版", "category": "會議", "location": "客廳", "done": now.hour >= 13},
        {"id": "cal-03", "day": "today", "date": today.isoformat(), "time": "18:40", "title": "慢跑 5 公里", "category": "健康", "location": "河濱公園", "done": False},
        {"id": "cal-04", "day": "today", "date": today.isoformat(), "time": "21:00", "title": "整理明日待辦", "category": "生活", "location": "書房", "done": False},
        {"id": "cal-05", "day": "tomorrow", "date": tomorrow.isoformat(), "time": "08:00", "title": "晨間伸展與早餐", "category": "健康", "location": "家中", "done": False},
        {"id": "cal-06", "day": "tomorrow", "date": tomorrow.isoformat(), "time": "10:30", "title": "魔鏡韌體更新", "category": "系統", "location": "書房", "done": False},
        {"id": "cal-07", "day": "tomorrow", "date": tomorrow.isoformat(), "time": "15:00", "title": "採買咖啡豆與水果", "category": "生活", "location": "市場", "done": False}
    ]


def ensure_calendar():
    if not _CALENDAR_ITEMS:
        _CALENDAR_ITEMS.extend(seed_calendar_items())
    return _CALENDAR_ITEMS


def calendar_day_for_date(date_value):
    today = datetime.now(TAIPEI_TZ).date()
    target = datetime.fromisoformat(date_value).date()
    if target == today:
        return "today"
    if target == today + timedelta(days=1):
        return "tomorrow"
    return "upcoming"


def normalize_calendar_item(payload, existing=None):
    existing = existing or {}
    today = datetime.now(TAIPEI_TZ).date()
    fallback_day = clean_text(payload.get("day") or existing.get("day"), 10) or "today"
    if fallback_day not in ("today", "tomorrow"):
        fallback_day = "today"
    date_value = clean_text(payload.get("date") or existing.get("date"), 10)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_value):
        try:
            datetime.fromisoformat(date_value)
        except ValueError:
            date_value = (today + timedelta(days=1 if fallback_day == "tomorrow" else 0)).isoformat()
    else:
        date_value = (today + timedelta(days=1 if fallback_day == "tomorrow" else 0)).isoformat()
    time_value = clean_text(payload.get("time") or existing.get("time"), 5)
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time_value):
        time_value = "09:00"
    title = clean_text(payload.get("title") or existing.get("title"), 60) or "未命名行程"
    location = clean_text(payload.get("location") or existing.get("location"), 80)
    category = clean_text(payload.get("category") or existing.get("category"), 10)
    if category not in CALENDAR_CATEGORIES:
        category = "生活"
    done_value = payload.get("done", existing.get("done", False))
    done = done_value is True or str(done_value).lower() in ("1", "true", "yes")
    return {
        "day": calendar_day_for_date(date_value),
        "date": date_value,
        "time": time_value,
        "title": title,
        "category": category,
        "location": location,
        "done": done,
    }


def next_calendar_id():
    numbers = [
        int(item["id"][4:])
        for item in _CALENDAR_ITEMS
        if re.fullmatch(r"cal-\d+", item.get("id", ""))
    ]
    return f"cal-{max(numbers, default=0) + 1:02d}"


def find_calendar_index(item_id):
    return next((index for index, item in enumerate(_CALENDAR_ITEMS) if item.get("id") == item_id), None)


def list_calendar_items():
    with _CALENDAR_LOCK:
        return [dict(item) for item in ensure_calendar()]


def create_calendar_item(payload):
    with _CALENDAR_LOCK:
        items = ensure_calendar()
        item = normalize_calendar_item(payload)
        item["id"] = next_calendar_id()
        items.append(item)
        return dict(item)


def update_calendar_item(item_id, payload):
    with _CALENDAR_LOCK:
        items = ensure_calendar()
        index = find_calendar_index(item_id)
        if index is None:
            return None
        item = normalize_calendar_item(payload, items[index])
        item["id"] = item_id
        items[index] = item
        return dict(item)


def delete_calendar_item(item_id):
    with _CALENDAR_LOCK:
        ensure_calendar()
        index = find_calendar_index(item_id)
        if index is None:
            return None
        return _CALENDAR_ITEMS.pop(index)


def calendar_data():
    items = list_calendar_items()
    for item in items:
        item["day"] = calendar_day_for_date(item["date"])
    day_rank = {"today": 0, "tomorrow": 1, "upcoming": 2}
    items.sort(key=lambda item: (day_rank.get(item["day"], 9), item.get("date", ""), item.get("time", ""), item.get("id", "")))
    return {"items": items, "updated_at": timestamp(seconds=True)}


NEWS_FEEDS = {
    "taiwan": {
        "label": "台灣",
        "sources": [
            {"name": "ETtoday", "url": "https://news.google.com/rss/search?q=site:ettoday.net&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"},
            {"name": "TVBS", "url": "https://news.google.com/rss/search?q=site:tvbs.com.tw&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"},
        ],
    },
    "world": {
        "label": "國際",
        "sources": [
            {"name": "BBC新聞", "url": "https://feeds.bbci.co.uk/zhongwen/trad/rss.xml"},
            {"name": "BBC新聞", "url": "https://rsshub.app/bbc/chinese"},
        ],
    },
    "tech": {
        "label": "科技",
        "sources": [
            {"name": "iThome", "url": "https://www.ithome.com.tw/rss"},
            {"name": "TechNews", "url": "https://technews.tw/feed/"},
        ],
    },
}

NEWS_FALLBACK = {
    "taiwan": [
        {"title": "台灣各地天氣轉穩，週末留意日夜溫差", "source": "ETtoday", "link": "https://www.ettoday.net/"},
        {"title": "通勤尖峰路況受關注，公共運輸調整資訊一次看", "source": "TVBS", "link": "https://news.tvbs.com.tw/"},
        {"title": "生活物價與民生議題受關注，最新政策動態整理", "source": "ETtoday", "link": "https://www.ettoday.net/"},
        {"title": "國內產業動態持續更新，人力需求成為市場焦點", "source": "TVBS", "link": "https://news.tvbs.com.tw/"},
        {"title": "地方重大新聞整理，掌握今日台灣重點事件", "source": "ETtoday", "link": "https://www.ettoday.net/"},
    ],
    "world": [
        {"title": "全球市場關注主要央行政策走向，國際局勢持續變動", "source": "BBC新聞", "link": "https://www.bbc.com/zhongwen/trad"},
        {"title": "國際能源與地緣政治議題升溫，各國展開新一輪協商", "source": "BBC新聞", "link": "https://www.bbc.com/zhongwen/trad"},
        {"title": "全球氣候議題再受討論，各地推動減碳新措施", "source": "BBC新聞", "link": "https://www.bbc.com/zhongwen/trad"},
        {"title": "國際科技與產業布局調整，供應鏈變化受矚目", "source": "BBC新聞", "link": "https://www.bbc.com/zhongwen/trad"},
        {"title": "世界各地重大新聞整理，快速掌握國際焦點", "source": "BBC新聞", "link": "https://www.bbc.com/zhongwen/trad"},
    ],
    "tech": [
        {"title": "生成式 AI 應用持續擴展，裝置端與雲端整合成趨勢", "source": "iThome", "link": "https://www.ithome.com.tw/"},
        {"title": "新一代模型強化多模態理解，智慧應用場景再擴大", "source": "TechNews", "link": "https://technews.tw/"},
        {"title": "智慧家居裝置整合趨勢明顯，跨平台連動成主流", "source": "iThome", "link": "https://www.ithome.com.tw/"},
        {"title": "穿戴與感測技術進步，健康監測應用更普及", "source": "TechNews", "link": "https://technews.tw/"},
        {"title": "科技產業關注資安與 AI 治理，企業加速布局", "source": "iThome", "link": "https://www.ithome.com.tw/"},
    ],
}


def _clean_news_title(value):
    title = clean_text(value, 180)
    if not title:
        return ""
    source_names = [
        "ETtoday新聞雲", "ETtoday",
        "TVBS 新聞網", "TVBS新聞網", "TVBS 新聞", "TVBS新聞", "TVBS",
        "BBC News 中文", "BBC中文網", "BBC中文", "BBC新聞",
        "中央社", "iThome", "TechNews 科技新報", "TechNews"
    ]
    for sep in (" | ", "｜", " - "):
        if sep in title:
            head, tail = title.rsplit(sep, 1)
            tail_s = tail.strip().lower()
            if sep != " - " or any(tail_s == s.lower() or tail_s.startswith(s.lower()) for s in source_names) or len(tail.strip()) <= 12:
                title = head.strip()
    for name in source_names:
        for sep in (" - ", " | ", "｜"):
            suffix = f"{sep}{name}"
            if title.lower().endswith(suffix.lower()):
                title = title[: -len(suffix)].strip()
    title = re.sub(r"\s+", " ", title).strip(" -|｜")
    return clean_text(title, 120)


def _parse_rss_datetime(value):
    value = clean_text(value, 80)
    if not value:
        return None
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TAIPEI_TZ)
    except Exception:
        pass
    fmts = [
        "%a, %d %b %Y %H:%M:%S %Z",
        "%a, %d %b %Y %H:%M:%S %z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d %H:%M:%S",
    ]
    for fmt in fmts:
        try:
            dt = datetime.strptime(value, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(TAIPEI_TZ)
        except Exception:
            continue
    return None


def _parse_rss_time(value):
    dt = _parse_rss_datetime(value)
    if dt is None:
        return datetime.now(TAIPEI_TZ).isoformat(timespec="seconds")
    return dt.isoformat(timespec="seconds")


def _format_news_time(value):
    dt = _parse_rss_datetime(value)
    if dt is None:
        dt = datetime.now(TAIPEI_TZ)
    return dt.strftime("%H:%M")


def fetch_news_feed(category):
    import xml.etree.ElementTree as ET

    category = category if category in NEWS_FEEDS else "taiwan"
    feed = NEWS_FEEDS[category]
    items = []
    seen_links = set()
    seen_titles = set()

    def add_item(title, link, source, pub_text=""):
        title = _clean_news_title(title)
        link = clean_text(link, 500)
        source = clean_text(source, 40) or clean_text(source_name_default, 40) or clean_text(feed.get("label"), 40) or "新聞"
        key_link = link.lower()
        key_title = title.lower()
        if not title or not link:
            return
        if key_link in seen_links or key_title in seen_titles:
            return
        dt = _parse_rss_datetime(pub_text) or datetime.now(TAIPEI_TZ)
        published_at = dt.isoformat(timespec="seconds")
        time_text = dt.strftime("%H:%M")
        seen_links.add(key_link)
        seen_titles.add(key_title)
        items.append({
            "id": f"news-{abs(hash(link)) % 1000000}",
            "title": title,
            "link": link,
            "source": source,
            "time": time_text,
            "published_at": published_at,
            "summary": "",
            "_sort_ts": int(dt.timestamp())
        })

    source_name_default = feed.get("label") or "新聞"
    for src in feed.get("sources", []):
        url = src.get("url", "")
        source_name = clean_text(src.get("name"), 40) or clean_text(feed.get("label"), 40) or "新聞"
        if not url:
            continue
        try:
            response = requests.get(url, timeout=8, headers={"User-Agent": "SmartMirror/1.0"})
            response.raise_for_status()
            root = ET.fromstring(response.content)
            rss_items = root.findall('.//item')
            if not rss_items:
                ns = {'a': 'http://www.w3.org/2005/Atom'}
                rss_items = root.findall('.//a:entry', ns)
            for item in rss_items:
                title = item.findtext('title') or ''
                link = item.findtext('link') or ''
                if not link:
                    link_el = item.find('link')
                    if link_el is not None:
                        link = link_el.attrib.get('href', '')
                    else:
                        ns = {'a': 'http://www.w3.org/2005/Atom'}
                        atom_link = item.find('a:link', ns)
                        if atom_link is not None:
                            link = atom_link.attrib.get('href', '')
                pub = (item.findtext('pubDate') or item.findtext('{http://purl.org/dc/elements/1.1/}date')
                       or item.findtext('published') or item.findtext('updated') or '')
                add_item(title, link, source_name, pub)
        except Exception:
            continue

    if not items:
        now = datetime.now(TAIPEI_TZ)
        for i, story in enumerate(NEWS_FALLBACK.get(category, NEWS_FALLBACK["taiwan"])):
            dt = now - timedelta(minutes=10 * (i + 1))
            published_at = dt.isoformat(timespec="seconds")
            items.append({
                "id": f"news-fallback-{category}-{i+1}",
                "title": _clean_news_title(story.get("title", "")),
                "link": clean_text(story.get("link", ""), 500),
                "source": clean_text(story.get("source", ""), 40) or (NEWS_FEEDS.get(category, {}).get("label") or "新聞"),
                "time": dt.strftime("%H:%M"),
                "published_at": published_at,
                "summary": "",
                "_sort_ts": int(dt.timestamp())
            })

    items.sort(key=lambda x: x.get("_sort_ts", 0), reverse=True)
    items = items[:5]
    for item in items:
        item.pop("_sort_ts", None)
    return {"category": category, "items": items[:5], "updated_at": timestamp(seconds=True)}


def news_data(category="taiwan", force=False):
    return fetch_news_feed(category)


def news_digest_for_chat(max_items=2):
    digest = {}
    for category in ("taiwan", "international", "tech"):
        try:
            data = news_data(category)
            titles = [clean_text((item or {}).get("title"), 60) for item in (data.get("items") or []) if clean_text((item or {}).get("title"), 60)]
        except Exception:
            titles = []
        digest[category] = titles[:max_items]
    return {
        "taiwan": digest.get("taiwan") or [],
        "international": digest.get("international") or [],
        "tech": digest.get("tech") or [],
    }


_ENGLISH_CACHE = {"date": None, "data": None}

_ENGLISH_FALLBACK = [
    {
        "word": "Resilience",
        "phonetic": "/rɪˈzɪliəns/",
        "part_of_speech": "n.",
        "translation": "韌性；彈力；恢復力",
        "sentence": "Building resilience helps you deal with challenges.",
        "sentence_cn": "培養韌性有助於你應對挑戰。",
        "cards": [
            {"word": "Adaptability", "pos": "n.", "meaning": "適應能力"},
            {"word": "Perseverance", "pos": "n.", "meaning": "堅持不懈"},
            {"word": "Fortitude", "pos": "n.", "meaning": "剛毅堅韌"}
        ],
    },
    {
        "word": "Clarity",
        "phonetic": "/ˈklærəti/",
        "part_of_speech": "n.",
        "translation": "清晰；明確",
        "sentence": "Clear goals bring clarity to your daily decisions.",
        "sentence_cn": "清楚的目標能讓你的日常決策更明確。",
        "cards": [
            {"word": "Focus", "pos": "n.", "meaning": "專注"},
            {"word": "Precision", "pos": "n.", "meaning": "精準"},
            {"word": "Insight", "pos": "n.", "meaning": "洞察力"}
        ],
    },
    {
        "word": "Momentum",
        "phonetic": "/moʊˈmentəm/",
        "part_of_speech": "n.",
        "translation": "動能；推進力",
        "sentence": "Small wins can build momentum for bigger goals.",
        "sentence_cn": "小小的成功能為更大的目標累積動能。",
        "cards": [
            {"word": "Progress", "pos": "n.", "meaning": "進展"},
            {"word": "Drive", "pos": "n.", "meaning": "動力"},
            {"word": "Consistency", "pos": "n.", "meaning": "一致性；持續"}
        ],
    },
]


def server_snapshot():
    started = time.perf_counter()
    if psutil is not None:
        try:
            with _CPU_LOCK:
                cpu = _CPU_PERCENT
            cpu = round(cpu, 1) if cpu is not None else 0.0
            memory = round(psutil.virtual_memory().percent, 1)
            disk = round(psutil.disk_usage(_PROJECT_DRIVE).percent, 1)
            if cpu >= 90 or memory >= 92 or disk >= 95:
                status = "DEGRADED"
            elif cpu >= 75 or memory >= 85 or disk >= 90:
                status = "BUSY"
            else:
                status = "HEALTHY"
            return {
                "status": status,
                "latency_ms": max(0.1, round((time.perf_counter() - started) * 1000, 2)),
                "api": "ONLINE",
                "cpu_percent": cpu,
                "memory_percent": memory,
                "disk_percent": disk,
                "uptime_seconds": int(time.time() - psutil.boot_time()),
                "process_uptime_seconds": int(time.time() - PROCESS_STARTED),
                "source": "psutil",
            }
        except Exception as error:
            app.logger.warning("Server metrics failed: %s", error)
    return {
        "status": "UNKNOWN",
        "latency_ms": max(0.1, round((time.perf_counter() - started) * 1000, 2)),
        "api": "ONLINE",
        "cpu_percent": None,
        "memory_percent": None,
        "disk_percent": None,
        "uptime_seconds": None,
        "process_uptime_seconds": int(time.time() - PROCESS_STARTED),
        "source": "unavailable",
    }


def system_data():
    now = datetime.now(TAIPEI_TZ)
    temperature = round(24.8 + (now.hour % 3) * 0.2, 1)
    humidity = 52 + (now.minute % 5)
    temp_score = max(0.0, 100 - abs(temperature - 24) * 6)
    humidity_score = max(0.0, 100 - abs(humidity - 50) * 1.4)
    score = int(max(0, min(100, round(temp_score * 0.6 + humidity_score * 0.4))))
    if score >= 80:
        label = "舒適"
    elif score >= 60:
        label = "尚可"
    else:
        label = "偏離舒適"
    devices = [
        {"name": "空氣清淨機", "status": "運轉中" if score >= 60 else "加強運轉", "value": "良好"},
        {"name": "除濕機", "status": "運轉中" if humidity >= 55 else "已關閉", "value": f"{humidity}%" if humidity >= 55 else "--"},
        {"name": "加濕器", "status": "運轉中" if humidity < 50 else "待機", "value": f"{humidity}%"},
    ]
    return {
        "sensors": {
            "temperature": temperature,
            "humidity": humidity,
            "source": "estimated",
        },
        "comfort": {"score": score, "label": label, "source": "estimated"},
        "server": server_snapshot(),
        "devices": devices,
        "devices_source": "simulated",
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    }


def date_key_taipei():
    return datetime.now(TAIPEI_TZ).strftime("%Y-%m-%d")


def _english_fallback(date_key):
    idx = sum(ord(c) for c in date_key) % len(_ENGLISH_FALLBACK)
    item = dict(_ENGLISH_FALLBACK[idx])
    item["kind"] = "DAILY WORD"
    item["streak"] = 7 + (sum(ord(c) for c in date_key) % 18)
    item["updated_at"] = timestamp(seconds=True)
    return item


def english_data(force=False):
    today = date_key_taipei()
    with _CACHE_LOCK:
        if not force and _ENGLISH_CACHE.get("date") == today and _ENGLISH_CACHE.get("data"):
            return dict(_ENGLISH_CACHE["data"])

    data = None
    client = gemini_client()
    if client is not None and types is not None:
        prompt = (
            "Generate one practical daily English learning item for a Taiwanese learner. "
            "Return ONLY valid JSON with this exact shape: "
            '{"kind":"DAILY WORD or DAILY PHRASE","word":"English word or phrase","phonetic":"IPA or easy phonetic","part_of_speech":"n./v./adj./phrase","translation":"Traditional Chinese meaning","sentence":"One practical English example sentence","sentence_cn":"Traditional Chinese translation of the sentence","cards":[{"word":"related word 1","pos":"n.","meaning":"繁中意思"},{"word":"related word 2","pos":"n.","meaning":"繁中意思"},{"word":"related word 3","pos":"n.","meaning":"繁中意思"}]} '
            f"Date: {today}. Make it useful and natural. No markdown."
        )
        try:
            config = types.GenerateContentConfig(temperature=0.7, max_output_tokens=350)
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=[types.Content(role="user", parts=[types.Part(text=prompt)])],
                config=config,
            )
            raw = str(getattr(response, "text", "") or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
            parsed = json.loads(raw)
            cards = []
            for c in (parsed.get("cards") or [])[:3]:
                if not isinstance(c, dict):
                    continue
                cards.append({
                    "word": clean_text(c.get("word"), 40),
                    "pos": clean_text(c.get("pos"), 12),
                    "meaning": clean_text(c.get("meaning"), 40),
                })
            while len(cards) < 3:
                seed = _ENGLISH_FALLBACK[0]["cards"][len(cards)]
                cards.append(dict(seed))
            data = {
                "kind": clean_text(parsed.get("kind"), 20) or "DAILY WORD",
                "word": clean_text(parsed.get("word"), 60) or "Resilience",
                "phonetic": clean_text(parsed.get("phonetic"), 60),
                "part_of_speech": clean_text(parsed.get("part_of_speech"), 20) or "n.",
                "translation": clean_text(parsed.get("translation"), 80),
                "sentence": clean_text(parsed.get("sentence"), 180),
                "sentence_cn": clean_text(parsed.get("sentence_cn"), 180),
                "cards": cards,
                "streak": 7 + (sum(ord(c) for c in today) % 18),
                "updated_at": timestamp(seconds=True),
            }
            if data["kind"] not in ("DAILY WORD", "DAILY PHRASE"):
                data["kind"] = "DAILY WORD"
        except Exception as error:
            app.logger.warning("English generation failed: %s", error)
            data = None

    if not data:
        data = _english_fallback(today)

    with _CACHE_LOCK:
        _ENGLISH_CACHE["date"] = today
        _ENGLISH_CACHE["data"] = dict(data)
    return data


def dashboard_advice(weather_data, scene="home"):
    weather_data = weather_data or {}
    daily = weather_data.get("daily") or {}
    ratings = weather_data.get("ratings") or {}
    aqi = ratings.get("aqi") or {}
    uv = ratings.get("uv") or {}
    rain = number(daily.get("rain_prob"), 0)
    diff = number(daily.get("max"), 0) - number(daily.get("min"), 0)
    items = [
        f"空氣品質{clean_text(aqi.get('label'), 12) or '普通'}（AQI {speech_number(aqi.get('value'))}），{clean_text(aqi.get('advice'), 40) or '留意空氣變化。'}",
        f"紫外線 {uv.get('value', '--')}（{clean_text(uv.get('label'), 12) or '中等'}），{clean_text(uv.get('advice'), 40) or '適度防曬。'}",
        f"降雨機率 {speech_number(rain)}%，{'建議攜帶雨具。' if rain >= 30 else '一般外出無虞。'}",
    ]
    scene = clean_text(scene, 20) or "home"
    if scene == "commute":
        items.append(f"日夜溫差 {speech_number(diff)} 度，建議分層穿搭。")
    elif scene == "outdoor":
        items.append(f"日夜溫差 {speech_number(diff)} 度，戶外活動記得補水與休息。")
    elif scene == "night":
        items.append("夜間氣溫較低，留意保暖與行車安全。")
    else:
        items.append(f"日夜溫差 {speech_number(diff)} 度，室內外溫差請適時調整。")
    return items[:4]


def dialogue_context(weather_data, agenda, scene, english=None, system=None):
    weather_data = weather_data or {}
    current = weather_data.get("current") or {}
    daily = weather_data.get("daily") or {}
    ratings = weather_data.get("ratings") or {}
    aqi = ratings.get("aqi") or {}
    uv = ratings.get("uv") or {}
    items = (agenda or {}).get("items") or []
    today_items = [item for item in items if item.get("day") == "today"]
    english = english or english_data()
    system = system or {}
    sensors = system.get("sensors") or {}
    comfort = system.get("comfort") or {}
    server = system.get("server") or {}
    devices = system.get("devices") or []
    now = datetime.now(TAIPEI_TZ)
    hourly = []
    for hour in (weather_data.get("hourly") or [])[:9]:
        if not isinstance(hour, dict):
            continue
        hourly.append({
            "time": clean_text(hour.get("time"), 5),
            "temp": number(hour.get("temp")),
            "rain_prob": number(hour.get("rain_prob")),
            "condition": clean_text((hour.get("weather") or {}).get("label"), 20),
        })
    device_items = []
    for device in devices:
        if not isinstance(device, dict):
            continue
        device_items.append({
            "name": clean_text(device.get("name"), 24),
            "status": clean_text(device.get("status"), 24),
            "value": clean_text(device.get("value"), 24),
        })
    cards = []
    for card in (english.get("cards") or []):
        if not isinstance(card, dict):
            continue
        cards.append({
            "word": clean_text(card.get("word"), 40),
            "pos": clean_text(card.get("pos"), 12),
            "meaning": clean_text(card.get("meaning"), 40),
        })
    return {
        "now": now.strftime("%Y-%m-%d %H:%M"),
        "time": taipei_time_label(),
        "scene": clean_text(scene, 20) or "home",
        "weather": {
            "city": clean_text(weather_data.get("city"), 20) or "這裡",
            "condition": clean_text(current.get("weather_label"), 20) or "多雲",
            "temperature": number(current.get("temp")),
            "feels_like": number(current.get("feels_like")),
            "humidity": number(current.get("humidity")),
            "precipitation": number(current.get("precipitation")),
            "wind_speed": number(current.get("wind_speed")),
            "wind_gust": number(current.get("wind_gust")),
            "max": number(daily.get("max")),
            "min": number(daily.get("min")),
            "rain_prob": number(daily.get("rain_prob")),
            "rain_peak": number(daily.get("rain_peak")),
            "rain_peak_time": clean_text(daily.get("rain_peak_time"), 5) or "--:--",
            "gust_peak": number(daily.get("gust_peak")),
            "gust_peak_time": clean_text(daily.get("gust_peak_time"), 5) or "--:--",
            "sunrise": clean_text(daily.get("sunrise"), 5) or "--:--",
            "sunset": clean_text(daily.get("sunset"), 5) or "--:--",
            "hourly": hourly,
        },
        "aqi": {
            "value": number(aqi.get("value") or current.get("aqi")),
            "label": clean_text(aqi.get("label"), 12) or "普通",
            "advice": clean_text(aqi.get("advice"), 60),
            "pm25": number(current.get("pm25")),
            "pm10": number(current.get("pm10")),
            "ozone": number(current.get("ozone")),
        },
        "uv": {
            "value": number(uv.get("value") or current.get("uv_index")),
            "label": clean_text(uv.get("label"), 12) or "中等",
            "advice": clean_text(uv.get("advice"), 60),
        },
        "calendar": {
            "today_count": len(today_items),
            "today_items": [{"time": clean_text(i.get("time"), 5), "title": clean_text(i.get("title"), 36), "location": clean_text(i.get("location"), 20), "category": clean_text(i.get("category"), 10)} for i in today_items],
        },
        "english": {
            "kind": clean_text(english.get("kind"), 20) or "DAILY WORD",
            "word": clean_text(english.get("word"), 60),
            "phonetic": clean_text(english.get("phonetic"), 60),
            "part_of_speech": clean_text(english.get("part_of_speech"), 20),
            "translation": clean_text(english.get("translation"), 80),
            "sentence": clean_text(english.get("sentence"), 180),
            "sentence_cn": clean_text(english.get("sentence_cn"), 180),
            "cards": cards,
        },
        "indoor": {
            "temperature": number(sensors.get("temperature")),
            "humidity": number(sensors.get("humidity")),
        },
        "comfort": {
            "score": number(comfort.get("score")),
            "label": clean_text(comfort.get("label"), 12) or "舒適",
        },
        "server": {
            "status": clean_text(server.get("status"), 20) or "HEALTHY",
            "api": clean_text(server.get("api"), 20) or "ONLINE",
            "latency_ms": number(server.get("latency_ms")),
            "cpu_percent": number(server.get("cpu_percent")),
            "memory_percent": number(server.get("memory_percent")),
            "disk_percent": number(server.get("disk_percent")),
            "uptime_seconds": number(server.get("uptime_seconds")),
        },
        "devices": device_items,
        "advice": dashboard_advice(weather_data, scene),
        "city": clean_text(weather_data.get("city"), 20) or "這裡",
        "temperature": number(current.get("temp")),
        "feels_like": number(current.get("feels_like")),
        "condition": clean_text(current.get("weather_label"), 20) or "多雲",
        "humidity": number(current.get("humidity")),
        "wind_speed": number(current.get("wind_speed")),
        "wind_gust": number(current.get("wind_gust")),
        "max": number(daily.get("max")),
        "min": number(daily.get("min")),
        "rain_prob": number(daily.get("rain_prob")),
        "rain_peak": number(daily.get("rain_peak")),
        "rain_peak_time": clean_text(daily.get("rain_peak_time"), 5) or "--:--",
        "gust_peak": number(daily.get("gust_peak")),
        "gust_peak_time": clean_text(daily.get("gust_peak_time"), 5) or "--:--",
        "sunrise": clean_text(daily.get("sunrise"), 5) or "--:--",
        "sunset": clean_text(daily.get("sunset"), 5) or "--:--",
        "aqi_value": number(aqi.get("value") or current.get("aqi")),
        "aqi_label": clean_text(aqi.get("label"), 12) or "普通",
        "pm25": number(current.get("pm25")),
        "pm10": number(current.get("pm10")),
        "ozone": number(current.get("ozone")),
        "uv_value": number(uv.get("value") or current.get("uv_index")),
        "uv_label": clean_text(uv.get("label"), 12) or "中等",
        "today_events": [{"time": clean_text(i.get("time"), 5), "title": clean_text(i.get("title"), 36)} for i in today_items],
        "indoor_temp": number(sensors.get("temperature")),
        "indoor_humidity": number(sensors.get("humidity")),
        "comfort_score": number(comfort.get("score")),
        "comfort_label": clean_text(comfort.get("label"), 12) or "舒適",
        "server_status": clean_text(server.get("status"), 20) or "HEALTHY",
        "server_api": clean_text(server.get("api"), 20) or "ONLINE",
        "server_latency": number(server.get("latency_ms")),
        "server_cpu": number(server.get("cpu_percent")),
        "server_memory": number(server.get("memory_percent")),
        "server_disk": number(server.get("disk_percent")),
        "server_uptime": number(server.get("uptime_seconds")),
    }


def compact_dialogue_context(context):
    weather = context.get("weather") or {}
    aqi = context.get("aqi") or {}
    uv = context.get("uv") or {}
    indoor = context.get("indoor") or {}
    comfort = context.get("comfort") or {}
    server = context.get("server") or {}
    devices = context.get("devices") or []
    advice = context.get("advice") or []
    hourly = weather.get("hourly") or []
    items = (context.get("calendar") or {}).get("today_items") or []
    digest = context.get("news_digest") or {}
    eng = context.get("english") or {}

    def join(values, limit=2):
        titles = [clean_text(value, 60) for value in (values or []) if clean_text(value, 60)]
        return "、".join(titles[:limit]) or "無"

    events = "、".join(
        f"{clean_text(i.get('time'), 5)} {clean_text(i.get('title'), 30)}"
        for i in items[:4]
    ) or "無"
    eng_cards = "、".join(
        f"{clean_text(c.get('word'), 30)}（{clean_text(c.get('pos'), 10)} {clean_text(c.get('meaning'), 30)}）"
        for c in (eng.get("cards") or []) if isinstance(c, dict)
    ) or "無"
    hourly_text = "、".join(
        f"{clean_text(h.get('time'), 5)} {h.get('temp')}°C 降雨{h.get('rain_prob')}%"
        for h in hourly[:6] if isinstance(h, dict)
    ) or "無"
    device_text = "、".join(
        f"{clean_text(d.get('name'), 20)}（{clean_text(d.get('status'), 20)}）"
        for d in devices if isinstance(d, dict)
    ) or "無"
    advice_text = "；".join(
        clean_text(item, 80) for item in advice if clean_text(item, 80)
    ) or "無"
    return (
        f"現在 {context.get('now')}（台北時間）\n"
        f"天氣：{weather.get('city')} {weather.get('condition')}，{weather.get('temperature')}°C"
        f"（體感 {weather.get('feels_like')}°C），高低溫 {weather.get('min')}~{weather.get('max')}°C，"
        f"濕度 {weather.get('humidity')}%，降雨 {weather.get('rain_prob')}%\n"
        f"風與降雨細節：風速 {weather.get('wind_speed')} km/h，現在陣風 {weather.get('wind_gust')} km/h，"
        f"今日最大陣風 {weather.get('gust_peak')} km/h（{weather.get('gust_peak_time')}），"
        f"最大降雨機率 {weather.get('rain_peak')}%（{weather.get('rain_peak_time')}），"
        f"日出 {weather.get('sunrise')}，日落 {weather.get('sunset')}\n"
        f"逐時預報：{hourly_text}\n"
        f"空氣：AQI {aqi.get('value')}（{aqi.get('label')}），PM2.5 {aqi.get('pm25')}，PM10 {aqi.get('pm10')}，"
        f"臭氧 {aqi.get('ozone')}，紫外線 {uv.get('value')}（{uv.get('label')}）\n"
        f"室內：{indoor.get('temperature')}°C，濕度 {indoor.get('humidity')}%，"
        f"舒適度 {comfort.get('score')}（{comfort.get('label')}）\n"
        f"系統：伺服器 {server.get('status')}，API {server.get('api')}，延遲 {server.get('latency_ms')} ms，"
        f"CPU {server.get('cpu_percent')}%，記憶體 {server.get('memory_percent')}%，磁碟 {server.get('disk_percent')}%，裝置：{device_text}\n"
        f"生活建議：{advice_text}\n"
        f"今日行程：{events}\n"
        f"新聞｜台灣：{join(digest.get('taiwan'), 1)}｜國際：{join(digest.get('international'), 1)}｜科技：{join(digest.get('tech'), 2)}\n"
        f"今日英文學習：類型 {clean_text(eng.get('kind'), 20) or 'DAILY WORD'}，單字/片語 {clean_text(eng.get('word'), 60) or '無'}"
        f"，音標 {clean_text(eng.get('phonetic'), 40) or '無'}，詞性 {clean_text(eng.get('part_of_speech'), 20) or '無'}"
        f"，中文意思 {clean_text(eng.get('translation'), 60) or '無'}\n"
        f"英文例句：{clean_text(eng.get('sentence'), 180) or '無'}（{clean_text(eng.get('sentence_cn'), 180) or '無'}）\n"
        f"相關單字卡：{eng_cards}"
    )

def _weather_wear_rain_tip(context):
    cond = str(context.get("condition") or "")
    rain = number(context.get("rain_prob"), 0)
    feels = context.get("feels_like")
    temp = number(feels if feels is not None else context.get("temperature"), 22)
    diff = number(context.get("max"), temp) - number(context.get("min"), temp)

    if any(k in cond for k in ("雨", "雷")) or rain >= 50:
        rain_tip = "正在下雨，出門務必帶傘並留意路滑" if "雨" in cond else f"降雨機率 {speech_number(rain)}%，出門記得帶傘"
    elif rain >= 30:
        rain_tip = f"降雨機率 {speech_number(rain)}%，建議隨身帶把折疊傘備用"
    else:
        rain_tip = "降雨機率低，不用特別帶傘"

    if temp <= 14:
        wear_tip = "天氣偏冷，建議穿厚外套或羽絨衣加強保暖"
    elif temp <= 18:
        wear_tip = "體感偏涼，適合長袖搭配防風外套或針織衫"
    elif temp <= 23:
        wear_tip = "氣候舒適微涼，穿薄長袖或加件薄外套剛好"
    elif temp <= 28:
        wear_tip = "天氣溫暖，穿短袖或透氣上衣即可"
    else:
        wear_tip = "天氣炎熱，建議穿輕薄透氣衣物並注意防曬補水"

    if diff >= 7 and temp > 16:
        wear_tip += "，早晚溫差較大採洋蔥式穿搭最保險"

    return f"{rain_tip}；{wear_tip}。"

def fallback_dialogue_reply(question, context):
    q = question or ""
    city = context.get("city") or "這裡"
    cond = context.get("condition") or "多雲"
    temp = context.get("temperature")
    feels = context.get("feels_like")
    rain = context.get("rain_prob")
    max_t = context.get("max")
    min_t = context.get("min")
    aqi = context.get("aqi_value")
    aqi_label = context.get("aqi_label") or "普通"
    events = context.get("today_events") or []
    indoor_t = context.get("indoor_temp")
    indoor_h = context.get("indoor_humidity")
    eng = context.get("english") or {}

    if re.search(r"英文|english|單字|片語|例句|發音|音標|學習|學什麼|字卡|卡片|單字卡|學習卡片|每日單字|今日單字", q, re.IGNORECASE):
        word = eng.get("word")
        if not word:
            try:
                eng = english_data()
            except Exception:
                eng = {}
            word = eng.get("word")
        if not word:
            return "目前沒有英文學習資料。"
        phonetic = eng.get("phonetic") or ""
        translation = eng.get("translation") or ""
        sentence = eng.get("sentence") or ""
        sentence_cn = eng.get("sentence_cn") or ""
        kind = eng.get("kind") or "DAILY WORD"
        label = "每日片語" if kind == "DAILY PHRASE" else "每日單字"
        if re.search(r"例句|造句|sentence", q, re.IGNORECASE):
            return f"今天的例句是：{sentence}（{sentence_cn}）"
        if english_card_intent(q):
            cards = [c for c in (eng.get("cards") or []) if isinstance(c, dict)]
            if cards:
                listed = "、".join(
                    f"{c.get('word', '')}（{c.get('pos', '')} {c.get('meaning', '')}）".strip()
                    for c in cards
                )
                return f"下面的三個單字卡是：{listed}。"
        return (
            f"今天的{label}是 {word}（{translation}），音標為 {phonetic}。"
            f"例句：{sentence}（{sentence_cn}）"
        )

    if re.search(r"新聞|消息|頭條|科技|國際|news", q, re.IGNORECASE):
        digest = context.get("news_digest") or {}
        category = None
        if re.search(r"科技|AI|人工智慧|技術|tech", q, re.IGNORECASE):
            category = "tech"
        elif re.search(r"國際|世界|全球|world|international", q, re.IGNORECASE):
            category = "international"
        elif re.search(r"台灣|臺灣|國內|本地|taiwan", q, re.IGNORECASE):
            category = "taiwan"
        labels = {"taiwan": "台灣", "international": "國際", "tech": "科技"}
        if category:
            titles = [clean_text(t, 80) for t in (digest.get(category) or []) if clean_text(t, 80)]
            label = labels[category]
            if titles:
                listed = "；".join(titles[:2])
                return f"今天的{label}新聞重點：{listed}。"
            return f"目前沒抓到最新{label}新聞，稍後再幫你確認。"
        parts = []
        for key in ("taiwan", "international", "tech"):
            titles = [clean_text(t, 80) for t in (digest.get(key) or []) if clean_text(t, 80)]
            if titles:
                parts.append(f"{labels[key]}：{titles[0]}")
        if parts:
            return "今天的新聞重點：" + "。".join(parts) + "。"
        return "目前沒抓到最新新聞，稍後再幫你確認。"

    if re.search(r"紫外線|防曬|UV", q, re.IGNORECASE):
        uv = context.get("uv") or {}
        return (
            f"目前紫外線指數 {speech_number(uv.get('value'))}，屬於「{uv.get('label') or '中等'}」，"
            f"{clean_text(uv.get('advice'), 40) or '記得做好防曬。'}"
        )

    if re.search(r"空氣|空污|霧霾|AQI|pm|PM2\.5|PM10|臭氧|懸浮微粒", q, re.IGNORECASE):
        aqi_data = context.get("aqi") or {}
        return (
            f"{city}目前空氣品質{aqi_data.get('label') or aqi_label}，AQI 大約 {speech_number(aqi_data.get('value') or aqi)}，"
            f"PM2.5 是 {speech_number(aqi_data.get('pm25'))}、PM10 是 {speech_number(aqi_data.get('pm10'))}、"
            f"臭氧 {speech_number(aqi_data.get('ozone'))}。{clean_text(aqi_data.get('advice'), 40)}"
        )

    if re.search(r"濕度|潮濕|乾燥", q):
        return f"{city}目前濕度大約 {speech_number(context.get('humidity'))}%。"

    if re.search(r"風速|陣風|風大|風", q):
        return (
            f"{city}現在風速約 {speech_number(context.get('wind_speed'))} 公里，"
            f"今日最大陣風 {speech_number(context.get('gust_peak'))} 公里，約在 {context.get('gust_peak_time')}。"
        )

    if re.search(r"日出|日落|太陽|日照", q):
        return f"今天日出時間是 {context.get('sunrise') or '--:--'}，日落是 {context.get('sunset') or '--:--'}。"

    if re.search(r"逐時|未來幾小時|接下來|預報|幾點會|會不會下雨|雨最大|降雨最大", q):
        hourly = (context.get("weather") or {}).get("hourly") or []
        if not hourly:
            return "目前沒有逐時預報資料。"
        parts = [
            f"{h.get('time')} 約 {speech_number(h.get('temp'))} 度、降雨 {speech_number(h.get('rain_prob'))}%"
            for h in hourly[:4]
        ]
        return "接下來幾小時：" + "；".join(parts) + f"。今天最大降雨機率 {speech_number(context.get('rain_peak'))}%，約在 {context.get('rain_peak_time')}。"

    if re.search(r"舒適|舒適度", q):
        return (
            f"目前室內舒適度 {speech_number(context.get('comfort_score'))} 分，屬於「{context.get('comfort_label') or '舒適'}」，"
            f"室溫 {speech_number(indoor_t)} 度、濕度 {speech_number(indoor_h)}%。"
        )

    if re.search(r"系統|伺服器|延遲|server|latency|裝置|設備|家電|清淨機|除濕|加濕", q, re.IGNORECASE):
        devices = context.get("devices") or []
        listed = "、".join(
            f"{clean_text(d.get('name'), 20)}（{clean_text(d.get('status'), 20)}）"
            for d in devices if isinstance(d, dict)
        ) or "沒有回報裝置"
        resources = ""
        if context.get("server_cpu") is not None:
            resources = (
                f"CPU {speech_number(context.get('server_cpu'))}%、"
                f"記憶體 {speech_number(context.get('server_memory'))}%。"
            )
        return (
            f"系統目前 {context.get('server_status') or '正常'}，API {context.get('server_api') or 'ONLINE'}，"
            f"延遲約 {speech_number(context.get('server_latency'))} 毫秒。{resources}裝置狀態：{listed}。"
        )

    if re.search(r"建議|提醒|注意什麼|生活建議|該注意|要注意", q):
        advice = context.get("advice") or []
        if advice:
            return "今天的生活建議：" + "；".join(clean_text(item, 60).rstrip("。；，") for item in advice[:3]) + "。"
        return "目前沒有特別的生活提醒。"

    if re.search(r"行程|安排|幾點|待辦|行事曆", q):
        def _mins(t):
            try:
                h, m = (t or "").split(":")[:2]
                return int(h) * 60 + int(m)
            except Exception:
                return -1
        filtered = list(events)
        period = "今天"
        if re.search(r"晚上|今晚|夜晚", q):
            filtered = [e for e in events if _mins(e.get("time")) >= 18 * 60]
            period = "今天晚上"
        elif re.search(r"早上|上午|清晨", q):
            filtered = [e for e in events if 5 * 60 <= _mins(e.get("time")) < 12 * 60]
            period = "今天早上"
        elif re.search(r"下午|中午", q):
            filtered = [e for e in events if 12 * 60 <= _mins(e.get("time")) < 18 * 60]
            period = "今天下午"
        if not filtered:
            return "你今天目前沒有排定行程。" if period == "今天" else f"你{period}沒有安排行程。"
        if len(filtered) == 1:
            e = filtered[0]
            return f"你{period}有 1 個行程：{e['time']} {e['title']}。"
        names = "、".join([f"{e['time']}{e['title']}" for e in filtered[:3]])
        more = "" if len(filtered) <= 3 else f"等共 {len(filtered)} 個"
        return f"你{period}有 {len(filtered)} 個行程，分別是{names}{more}。"

    if re.search(r"室內|溫濕度|家裡", q):
        if indoor_t is None:
            return "目前沒有室內溫濕度資料。"
        return f"室內現在 {speech_number(indoor_t)} 度，濕度 {speech_number(indoor_h)}%。"

    if re.search(r"雨|傘", q):
        return f"{city}今天降雨機率大約 {speech_number(rain)}%，{_weather_wear_rain_tip(context)}"

    if re.search(r"穿|衣服|外套|穿搭", q):
        feels_txt = f"，體感 {speech_number(feels)} 度" if feels is not None else ""
        return f"{city}現在{cond}、氣溫 {speech_number(temp)} 度{feels_txt}。{_weather_wear_rain_tip(context)}"

    if re.search(r"天氣|氣溫|幾度|冷|熱|溫度", q):
        feels_txt = f"（體感 {speech_number(feels)} 度）" if feels is not None else ""
        return (
            f"{city}現在{cond}，氣溫 {speech_number(temp)} 度{feels_txt}，"
            f"高低溫 {speech_number(max_t)} 到 {speech_number(min_t)} 度。"
            f"相對濕度 {speech_number(context.get('humidity'))}%，"
            f"風速 {speech_number(context.get('wind_speed'))} 公里、最大陣風 {speech_number(context.get('gust_peak'))} 公里，"
            f"降雨機率 {speech_number(rain)}%，今日日出 {context.get('sunrise') or '--:--'}、日落 {context.get('sunset') or '--:--'}。"
            f"{_weather_wear_rain_tip(context)}"
        )
    return "我可以幫你查天氣細節、逐時預報、空氣品質與紫外線、舒適度、系統狀態、今天行程、最新新聞或每日英文學習，你想了解哪一個呢？"


def rewrite_dialogue_with_ai(question, context, weather_data=None, agenda=None, news=None, news_digest=None, history=None):
    fallback = strip_dialogue_style(fallback_dialogue_reply(question, context))
    if english_card_intent(question):
        return fallback
    system_instruction = f"""{VOICE_STYLE_INSTRUCTIONS}

【儀表板即時資料】
{compact_dialogue_context(context)}

回答規則：
- 天氣、空氣、紫外線、行程、新聞、每日英文學習等問題，直接依據上面的資料回答。
- 若詢問「濕度、風速、陣風、日出、日落、逐時預報、未來幾小時、降雨最大時段、PM2.5、PM10、臭氧、舒適度、系統/伺服器/延遲/CPU/記憶體/磁碟、裝置狀態、生活建議」等儀表板上的即時資訊，必須使用上面【儀表板即時資料】中的對應欄位回答，不要回答「不知道」。
- 使用者只問「濕度」時，回答天氣（室外）濕度；只有明確問「室內濕度」或「感測器」時才回答室內數值。
- 當使用者詢問「今天的英文學習是什麼」、「每日英文」、「每日單字」、「今日單字」、「今天學什麼」、「片語」時，回答【今日英文學習】最上面的每日單字／片語（含音標、詞性、中文意思、例句），絕對不要改答天氣或其他主題。
- 每日英文學習的標準回答格式：「今天的每日單字是 Momentum（動態；推進力），音標為 /moʊˈmentəm/。例句：Small wins can build momentum for bigger goals.（小小的成功能為更大的目標累積動能。）」若資料類型是片語，則改說「今天的每日片語是 …」。
- 若使用者問「例句」就只回例句與中文對照。
- 若使用者只問「單字」、「有哪些單字」、「三個單字」、「字卡」、「學習卡片」、「相關單字」或「下面的字卡」，必須只列出【相關單字卡】的三個單字（單字＋詞性＋中文），不要回答上面的每日片語。
- 不要用「嗨」開頭，也不要用「喲／唷／喔／哦／呀／啊」等語尾助詞結尾。
- 問「科技/國際/台灣新聞」或「最新新聞」時，必須引用新聞對應類別的標題，絕對不要改答天氣。
- 一般知識或閒聊可用你的知識自然回答；只回答問題，不要硬塞無關的天氣或行程。
- 問「今晚」只看 18:00 後，問「早上」只看 05:00-11:59，問「下午」只看 12:00-17:59。
- 問「今天天氣如何」或整體天氣狀況時，用 2~3 句簡潔口語回答，只說目前天氣狀況、現在氣溫與體感溫度（若風勢強勁或降雨機率高再順帶提醒），並在最後給出一句具體的穿衣與帶傘建議；其餘濕度、風速細節與日出日落時間等，除非使用者主動詢問否則不要念出。
- 務必用 2~3 句簡潔、親切、自然的口語回答，適合直接語音播放。"""
    if gemini_client() is not None:
        try:
            answer = strip_dialogue_style(gemini_chat(system_instruction, question, history=history))
            if answer:
                return answer
        except Exception as error:
            app.logger.warning("Gemini dialogue failed: %s", error)
    return fallback


SCENE_LABELS = {
    "home": "居家模式",
    "commute": "通勤模式",
    "outdoor": "戶外模式",
    "night": "夜間模式",
}


def _greeting_by_hour(hour):
    if 5 <= hour < 11:
        return "早安"
    if 11 <= hour < 17:
        return "午安"
    if 17 <= hour < 22:
        return "晚安"
    return "夜深了"


def advisory_speech(weather_data=None, scene="home"):
    weather_data = weather_data or {}
    current = weather_data.get("current") or {}
    daily = weather_data.get("daily") or {}
    ratings = weather_data.get("ratings") or {}
    aqi = ratings.get("aqi") or {}
    uv = ratings.get("uv") or {}
    city = clean_text(weather_data.get("city"), 20) or "這裡"
    condition = clean_text(current.get("weather_label"), 20) or "多雲"
    temp = speech_number(current.get("temp"))
    feels = speech_number(current.get("feels_like"))
    rain = speech_number(daily.get("rain_prob"))
    max_t = speech_number(daily.get("max"))
    min_t = speech_number(daily.get("min"))
    now = datetime.now(TAIPEI_TZ)
    scene_label = SCENE_LABELS.get(clean_text(scene, 20) or "home", "居家模式")

    parts = [f"{_greeting_by_hour(now.hour)}，現在是{scene_label}。"]
    weather_line = f"{city}目前{condition}，氣溫 {temp} 度，體感 {feels} 度，今天高低溫 {max_t} 到 {min_t} 度"
    if rain is not None:
        weather_line += f"，降雨機率 {rain}%"
    parts.append(weather_line + "。")

    if uv.get("label") or uv.get("value"):
        parts.append(f"紫外線 {speech_number(uv.get('value'))}，屬於{clean_text(uv.get('label'), 12) or '中等'}。")
    if aqi.get("label") or aqi.get("value"):
        parts.append(f"空氣品質{clean_text(aqi.get('label'), 12) or '普通'}，AQI {speech_number(aqi.get('value'))}。")

    return "".join(parts)


def build_broadcast_instructions(weather_data=None, scene="home"):
    weather_data = weather_data or {}
    current = weather_data.get("current") or {}
    daily = weather_data.get("daily") or {}
    ratings = weather_data.get("ratings") or {}
    aqi = ratings.get("aqi") or {}
    uv = ratings.get("uv") or {}
    city = clean_text(weather_data.get("city"), 20) or "所選地區"
    scene_hint = {
        "home": "以居家陪伴的口吻做溫暖摘要。",
        "commute": "以出門前提醒的口吻，重點提醒天氣與出行。",
        "outdoor": "以活潑貼心的口吻，重點提醒戶外注意事項。",
        "night": "以放鬆安定的口吻，做晚間簡短總結。"
    }.get(scene, "以自然親切的口吻做摘要。")
    weather_line = (
        f"- 地區：{city}\n"
        f"- 現在：{clean_text(current.get('weather_label'), 20) or '多雲'}，"
        f"氣溫 {speech_number(current.get('temp'))} 度，體感 {speech_number(current.get('feels_like'))} 度\n"
        f"- 今日高低溫：{speech_number(daily.get('max'))} 到 {speech_number(daily.get('min'))} 度，"
        f"降雨機率 {speech_number(daily.get('rain_prob'))}%\n"
        f"- 紫外線：{speech_number(uv.get('value'))}（{clean_text(uv.get('label'), 12) or '中等'}）\n"
        f"- 空氣品質：AQI {speech_number(aqi.get('value'))}（{clean_text(aqi.get('label'), 12) or '普通'}）"
    )
    return f"""{VOICE_STYLE_INSTRUCTIONS}

情境：{scene_hint}

【播報範圍】
- 只播報 {city} 的天氣與環境重點，不要提到行事曆、行程、新聞或其他主題。
- 以下資料就是使用者選擇的地區，請忠實使用，絕對不要替換成其他城市。
{weather_line}"""


def resolve_broadcast_weather(payload, weather_data=None, city_arg=None):
    weather_data = weather_data or {}
    requested = clean_text(
        payload.get("city") or city_arg or weather_data.get("city_key") or weather_data.get("city") or "Taipei",
        30,
    ) or "Taipei"
    key = normalize_city(requested)
    try:
        return cached_environment(key), key
    except Exception:
        return weather_data, key


def rewrite_with_ai(text, weather_data=None, scene="home"):
    instructions = build_broadcast_instructions(weather_data, scene)
    prompt = (
        "請用自然、親切、有感情的口吻，把以下重點改寫成 2 到 3 句適合語音播放的繁體中文天氣播報稿，"
        "只保留天氣與環境資訊，不要加入行事曆、行程或新聞，也不要更改播報地區，"
        "不要使用 markdown、條列或表情符號：\n" + text
    )
    if gemini_client() is not None:
        try:
            answer = gemini_chat(instructions, prompt)
            if answer:
                return answer
        except Exception as error:
            app.logger.warning("Gemini advisory failed: %s", error)
    try:
        answer = ollama_chat(instructions, prompt)
        if answer:
            return answer
    except Exception as error:
        app.logger.warning("Ollama advisory failed: %s", error)
    return text


@app.route("/")
def index():
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), "index.html")


@app.route("/api/chat", methods=["POST"])
@app.route("/api/dialogue", methods=["POST"])
def chat():
    payload = request.get_json(silent=True) or {}
    question = clean_text(payload.get("message"), 200) or clean_text(payload.get("question"), 200)
    if not question:
        return jsonify({"status": "error", "message": "請提供 message"}), 400
    history = normalize_history(payload.get("history"), question)

    weather_data = payload.get("weather")
    city = clean_text(payload.get("city") or (weather_data or {}).get("city_key") or "Taipei", 30) or "Taipei"
    if not weather_data:
        try:
            weather_data = cached_environment(city)
        except Exception:
            weather_data = {}
    agenda = payload.get("agenda") or calendar_data()
    english = payload.get("english") or english_data()
    system = payload.get("system") or system_data()
    news_digest = news_digest_for_chat(max_items=2)
    payload_news = payload.get("news") or {}
    if isinstance(payload_news, dict):
        cat = clean_text(payload_news.get("category"), 20).lower()
        titles = [clean_text((i or {}).get("title"), 60) for i in (payload_news.get("items") or []) if clean_text((i or {}).get("title"), 60)]
        if cat in news_digest and titles:
            news_digest[cat] = titles[:2]
    context = dialogue_context(weather_data, agenda, payload.get("scene"), english, system)
    context["news_digest"] = news_digest
    answer = rewrite_dialogue_with_ai(question, context, weather_data, agenda, payload_news, news_digest=news_digest, history=history)
    return jsonify({
        "status": "success",
        "text": answer,
        "ssml": build_ssml(answer),
        "voice": REALTIME_VOICE,
    })


@app.route("/api/environment", methods=["GET"])
def get_environment():
    city_key = request.args.get("city", "Taipei")
    force = request.args.get("force") == "1"
    try:
        return jsonify({"status": "success", "data": cached_environment(city_key, force)})
    except Exception as error:
        return jsonify({"status": "error", "message": str(error)}), 502


@app.route("/api/weather", methods=["GET"])
def get_weather():
    city_key = request.args.get("city", "Taipei")
    try:
        data = cached_environment(city_key)
        current = data["current"]
        weather_data = {
            "city": data["city"],
            "temp": current["temp"],
            "windspeed": current["wind_speed"],
            "max_temp": data["daily"]["max"],
            "min_temp": data["daily"]["min"],
            "rain_prob": data["daily"]["rain_prob"],
            "aqi": current["aqi"],
            "uv_index": current["uv_index"],
        }
        return jsonify({"status": "success", "data": weather_data})
    except Exception as error:
        return jsonify({"status": "error", "message": str(error)}), 502


@app.route("/api/calendar", methods=["GET"])
def get_calendar():
    return jsonify({"status": "success", "source": "memory", "data": calendar_data()})


@app.route("/api/calendar", methods=["POST"])
def create_calendar():
    item = create_calendar_item(request.get_json(silent=True) or {})
    return jsonify({"status": "success", "source": "memory", "item": item, "data": calendar_data()}), 201


@app.route("/api/calendar/<item_id>", methods=["PUT"])
def update_calendar(item_id):
    item = update_calendar_item(item_id, request.get_json(silent=True) or {})
    if item is None:
        return jsonify({"status": "error", "message": "找不到指定行程"}), 404
    return jsonify({"status": "success", "source": "memory", "item": item, "data": calendar_data()})


@app.route("/api/calendar/<item_id>", methods=["DELETE"])
def delete_calendar(item_id):
    item = delete_calendar_item(item_id)
    if item is None:
        return jsonify({"status": "error", "message": "找不到指定行程"}), 404
    return jsonify({"status": "success", "source": "memory", "item": item, "data": calendar_data()})


@app.route("/api/news", methods=["GET"])
def get_news():
    category = clean_text(request.args.get("category", "taiwan"), 20).lower() or "taiwan"
    if category not in NEWS_FEEDS:
        category = "taiwan"
    data = news_data(category)
    return jsonify({"status": "success", "source": "rss", "data": data})


@app.route("/api/english", methods=["GET"])
def get_english():
    force = request.args.get("force") == "1"
    data = english_data(force=force)
    source = "gemini" if gemini_client() is not None else "local"
    payload = {"status": "success", "source": source, "data": data}
    return Response(json.dumps(payload, ensure_ascii=False), content_type="application/json; charset=utf-8")


@app.route("/api/system", methods=["GET"])
def get_system():
    return jsonify({"status": "success", "source": "mixed", "data": system_data()})


@app.route("/api/advisory", methods=["GET", "POST"])
def get_advisory():
    payload = request.get_json(silent=True) if request.method == "POST" else None
    payload = payload or {}
    scene = clean_text(payload.get("scene") or request.args.get("scene", "home"), 20) or "home"
    weather_data, city = resolve_broadcast_weather(payload, payload.get("weather"), request.args.get("city"))
    if not weather_data.get("current"):
        return jsonify({"status": "error", "message": "無法取得所選地區的天氣資料"}), 502
    text = advisory_speech(weather_data, scene)
    text = rewrite_with_ai(text, weather_data, scene)
    text = strip_dialogue_style(text) or text
    return jsonify({
        "status": "success",
        "text": text,
        "ssml": build_ssml(text),
        "voice": REALTIME_VOICE,
        "instructions": build_broadcast_instructions(weather_data, scene),
        "city": city,
        "city_name": weather_data.get("city"),
        "sources": ["weather"]
    })


@app.route("/api/generate_speech", methods=["POST"])
def generate_speech():
    payload = request.get_json(silent=True) or {}
    scene = clean_text(payload.get("scene"), 20) or "home"
    weather_data, city = resolve_broadcast_weather(payload, payload.get("weather"))
    if not weather_data.get("current"):
        weather_data = {"city": city, "city_key": city, "current": {}, "daily": {}, "ratings": {}}
    text = advisory_speech(weather_data, scene)
    text = rewrite_with_ai(text, weather_data, scene)
    text = strip_dialogue_style(text) or text
    return jsonify({
        "status": "success",
        "text": text,
        "ssml": build_ssml(text),
        "voice": REALTIME_VOICE,
        "instructions": build_broadcast_instructions(weather_data, scene),
        "city": city,
        "city_name": weather_data.get("city"),
        "sources": ["weather"]
    })


@app.route("/api/realtime/session", methods=["GET", "POST"])
def realtime_session():
    payload = request.get_json(silent=True) if request.method == "POST" else None
    payload = payload or {}
    scene = clean_text(payload.get("scene") or request.args.get("scene") or "home", 20) or "home"
    weather_data = payload.get("weather")
    city = clean_text(payload.get("city") or (weather_data or {}).get("city_key") or request.args.get("city") or "Taipei", 30) or "Taipei"
    if not weather_data:
        try:
            weather_data = cached_environment(city)
        except Exception:
            weather_data = {"city": city, "current": {}, "daily": {}, "ratings": {}}
    agenda = payload.get("agenda") or calendar_data()
    news = payload.get("news") or news_data()
    digest = news_digest_for_chat(max_items=2)
    instructions = build_voice_instructions(weather_data, agenda, news, scene, news_digest=digest)
    session = {
        "model": "gpt-4o-realtime-preview",
        "voice": REALTIME_VOICE,
        "modalities": ["audio", "text"],
        "instructions": instructions,
        "input_audio_transcription": {"model": "whisper-1"},
        "turn_detection": {"type": "server_vad"},
        "temperature": 0.8,
    }
    return jsonify({"status": "success", "voice": REALTIME_VOICE, "instructions": instructions, "session": session})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=os.getenv("FLASK_DEBUG") == "1")