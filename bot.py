import json
import os
import socket
import subprocess
import time
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

# Примусово використовуємо IPv4 та зменшений розмір TCP-пакетів (MSS 1200)
_orig_create_connection = socket.create_connection


def _small_mss_create_connection(
    address,
    timeout=socket._GLOBAL_DEFAULT_TIMEOUT,
    source_address=None,
    *,
    all_errors=False
):
    host, port = address
    err = None
    for res in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM):
        af, socktype, proto, canonname, sa = res
        sock = None
        try:
            sock = socket.socket(af, socktype, proto)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG, 1200)
            except OSError:
                pass
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sa)
            return sock
        except OSError as exc:
            err = exc
            if sock is not None:
                sock.close()
    if err is not None:
        raise err
    raise OSError("getaddrinfo returns an empty list")


socket.create_connection = _small_mss_create_connection

# --- НАЛАШТУВАННЯ ---
LAT = 49.5535
LON = 25.5948
KYIV_TZ = ZoneInfo("Europe/Kyiv")
STATE_FILE = "state.json"
USER_AGENT = "WeatherTernopilBot/1.1 (https://github.com/soulwraith2205/WeatherTernopil)"

# Тихі години (бот не надсилає сповіщення вночі)
QUIET_HOUR_START = 22   # з 22:00
QUIET_HOUR_END = 7      # до 07:00 ранку

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
raw_channel_id = os.environ["CHANNEL_ID"].strip()
CHANNEL_ID = (
    raw_channel_id
    if raw_channel_id.startswith(("@", "-"))
    else f"@{raw_channel_id}"
)

WEATHER_TEMPLATES = {
    "thunderstorm": {
        "header": "⚡ У Тернополі очікується гроза",
        "text": "Наближається гроза. Можливі грозові розряди та рвучкий вітер."
    },
    "hail": {
        "header": "🧊 Обережно: очікується град",
        "text": "Наближається гроза з градом. Подбайте про укриття та захист авто."
    },
    "freezing_rain": {
        "header": "❄️ У Тернополі очікується крижаний дощ",
        "text": "На дорогах і тротуарах швидко утвориться ожеледь. Будьте максимально обережні."
    },
    "ice_pellets": {
        "header": "🧊 Очікується льодяна крупа",
        "text": "Можлива крижана мряка або крупа. На дорогах може бути слизько."
    },
    "black_ice": {
        "header": "⚠️ На дорогах очікується ожеледиця",
        "text": "Через зниження температури покриття стане слизьким. Будьте уважні за кермом та під час ходьби."
    },
    "blizzard": {
        "header": "🌨️ У Тернополі очікується хуртовина",
        "text": "Снігопад супроводжуватиметься сильними поривами вітру та погіршенням видимості."
    },
    "snow": {
        "header": "❄️ У Тернополі очікується сніг",
        "text": "Очікується снігопад."
    },
    "snow_grains": {
        "header": "🌨️ Очікується снігова крупа",
        "text": "У місті прогнозують дрібну снігову крупу."
    },
    "downpour": {
        "header": "⛈️ У Тернополі очікується сильна злива",
        "text": "Наближається інтенсивний дощ. Візьміть парасольку та врахуйте можливе підтоплення вулиць."
    },
    "rain": {
        "header": "🌧️ У Тернополі очікується дощ",
        "text": "Не забудьте взяти парасольку."
    },
    "drizzle": {
        "header": "🌦️ У Тернополі очікується мряка",
        "text": "Прогнозують дрібну мряку та підвищену вологість."
    },
    "fog": {
        "header": "🌫️ У Тернополі очікується туман",
        "text": "Видимість на дорогах може суттєво знизитися. Водіям варто дотримуватися безпечної дистанції."
    },
    "wind": {
        "header": "💨 Очікуються сильні пориви вітру",
        "text": "Посилиться вітер. Не залишайте авто та не стійте під старими деревами й білбордами."
    },
    "extreme_heat": {
        "header": "☀️ У Тернополі очікується сильна спека",
        "text": "Пийте більше води, уникайте тривалого перебування на сонці та не залишайте дітей чи тварин у зачиненому авто."
    }
}

EVENTS_48H = {
    "rain", "downpour", "drizzle",
    "snow", "blizzard", "snow_grains",
    "freezing_rain", "ice_pellets",
    "thunderstorm", "hail"
}

SNOW_EVENTS = {"snow", "blizzard", "snow_grains"}

WEEKDAYS_UA = {
    0: "у понеділок",
    1: "у вівторок",
    2: "у середу",
    3: "у четвер",
    4: "у п'ятницю",
    5: "у суботу",
    6: "у неділю",
}


def is_quiet_hours(now_dt: datetime) -> bool:
    hour = now_dt.hour
    if QUIET_HOUR_START > QUIET_HOUR_END:
        return hour >= QUIET_HOUR_START or hour < QUIET_HOUR_END
    return QUIET_HOUR_START <= hour < QUIET_HOUR_END


def load_state() -> dict:
    if not os.path.exists(STATE_FILE):
        return {}
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def http_get_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        cmd = [
            "curl", "--http1.1", "-4", "-s", "-S", "-f",
            "--max-time", str(timeout),
            "-A", USER_AGENT,
            url
        ]
        res = subprocess.run(cmd, capture_output=True, check=True)
        return json.loads(res.stdout.decode("utf-8"))


def http_post_json(url: str, payload: dict, retries: int = 3) -> bytes:
    raw_body = json.dumps(payload).encode("utf-8")
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                url,
                data=raw_body,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.read()
        except Exception as e:
            print(f"Спроба {attempt} відправки в Telegram не вдалася: {e}")
            if attempt == retries:
                cmd = [
                    "curl", "--http1.1", "-4", "-s", "-S", "--max-time", "25",
                    "-X", "POST", url,
                    "-H", "Content-Type: application/json",
                    "-d", raw_body.decode("utf-8")
                ]
                res = subprocess.run(cmd, capture_output=True, check=True)
                return res.stdout
            time.sleep(3 * attempt)
    return b""


def fetch_hourly_forecast() -> list[dict]:
    """Повертає погодинний прогноз із MET Norway (основний) або Open-Meteo (резерв)."""
    try:
        met_url = (
            f"https://api.met.no/weatherapi/locationforecast/2.0/complete"
            f"?lat={LAT}&lon={LON}"
        )
        data = http_get_json(met_url, timeout=20)
        timeseries = data["properties"]["timeseries"]
        rows = []

        for item in timeseries:
            dt = datetime.fromisoformat(item["time"].replace("Z", "+00:00")).astimezone(KYIV_TZ)
            instant = item["data"]["instant"]["details"]
            temp = instant.get("air_temperature")
            wind = instant.get("wind_speed") or 0.0
            gust = instant.get("wind_speed_of_gust")
            if gust is None:
                gust = wind * 1.35

            block = item["data"].get("next_1_hours") or item["data"].get("next_6_hours")
            if not block:
                continue

            symbol = block.get("summary", {}).get("symbol_code", "")
            details = block.get("details", {})
            precip = details.get("precipitation_amount") or 0.0
            prob = details.get("probability_of_precipitation")

            is_snow_symbol = "snow" in symbol or "sleet" in symbol
            if is_snow_symbol and precip > 0:
                ratio = 1.3 if (temp is not None and temp <= -2.0) else 0.9
                snow_cm = precip * ratio
            else:
                snow_cm = 0.0

            rows.append({
                "dt": dt,
                "symbol": symbol,
                "prob": round(prob) if prob is not None else None,
                "gust": gust,
                "temp": temp,
                "precip": precip,
                "snow_cm": snow_cm
            })

        print("Джерело погоди: MET Norway (Yr.no)")
        return rows
    except Exception as e:
        print(f"MET Norway недоступний ({e}), переключаюся на Open-Meteo...")

    om_url = (
        f"https://api.open-meteo.com/v1/forecast?"
        f"latitude={LAT}&longitude={LON}"
        f"&hourly=weather_code,precipitation_probability,wind_gusts_10m,temperature_2m,precipitation,snowfall"
        f"&wind_speed_unit=ms&timezone=Europe%2FKyiv&forecast_days=3"
    )
    data = http_get_json(om_url, timeout=25)
    hourly = data["hourly"]
    rows = []

    for t_str, code, prob, gust, temp, precip, snow_cm in zip(
        hourly["time"],
        hourly["weather_code"],
        hourly["precipitation_probability"],
        hourly["wind_gusts_10m"],
        hourly["temperature_2m"],
        hourly["precipitation"],
        hourly.get("snowfall", [0.0] * len(hourly["time"]))
    ):
        dt = datetime.fromisoformat(t_str).replace(tzinfo=KYIV_TZ)
        symbol = open_meteo_code_to_symbol(code)
        rows.append({
            "dt": dt,
            "symbol": symbol,
            "prob": prob,
            "gust": gust or 0.0,
            "temp": temp,
            "precip": precip or 0.0,
            "snow_cm": snow_cm or 0.0
        })

    print("Джерело погоди: Open-Meteo (резерв)")
    return rows


def open_meteo_code_to_symbol(code: int) -> str:
    if code in (96, 99):
        return "hail_and_thunder"
    if code == 95:
        return "rainandthunder"
    if code in (66, 67):
        return "freezing_rain"
    if code in (56, 57):
        return "sleet"
    if code in (75, 86):
        return "heavysnow"
    if code in (71, 73, 77, 85):
        return "snow"
    if code in (65, 82):
        return "heavyrain"
    if code in (61, 63, 80, 81):
        return "rain"
    if code in (51, 53, 55):
        return "drizzle"
    if code in (45, 48):
        return "fog"
    return "clearsky"


def format_approx_time(event_dt: datetime, now_dt: datetime) -> str:
    today = now_dt.date()
    event_date = event_dt.date()

    if event_date == today:
        day_str = "сьогодні"
    elif event_date == today + timedelta(days=1):
        day_str = "завтра"
    else:
        day_str = WEEKDAYS_UA[event_dt.weekday()]

    hour = event_dt.hour
    if 0 <= hour < 6:
        part_of_day = "вночі"
    elif 6 <= hour < 12:
        part_of_day = "вранці"
    elif 12 <= hour < 18:
        part_of_day = "вдень"
    else:
        part_of_day = "ввечері"

    return f"{day_str} {part_of_day} (близько {event_dt.strftime('%H:%M')})"


def format_temp(temp: float) -> str:
    t = round(temp)
    return f"+{t}°C" if t > 0 else f"{t}°C"


def format_snow_amount(snow_cm: float) -> str:
    if snow_cm < 0.5:
        return "незначний (до 0.5 см за 48 год)"
    rounded = round(snow_cm, 1)
    if rounded.is_integer():
        return f"близько {int(rounded)} см (за 48 год)"
    return f"близько {rounded} см (за 48 год)"


def calc_48h_snow_cm(rows: list[dict], now_kyiv: datetime, horizon_48h: datetime) -> float:
    """Рахує сумарну кількість снігу в сантиметрах за найближчі 48 годин."""
    return sum(
        row["snow_cm"]
        for row in rows
        if now_kyiv < row["dt"] <= horizon_48h
    )


def classify_row(row: dict, is_wet: bool, had_recent_moisture: bool) -> list[str]:
    events = []
    symbol = row["symbol"]
    gusts_ms = row["gust"]
    prob = row["prob"]
    temp = row["temp"]
    precip = row["precip"]

    has_precip_chance = prob is None or prob >= 40
    has_real_precip = precip >= 0.2
    has_drizzle_precip = precip >= 0.1

    if has_precip_chance:
        if "hail" in symbol and has_real_precip:
            events.append("hail")
        elif "thunder" in symbol and has_real_precip:
            events.append("thunderstorm")
        elif "freezing" in symbol and has_drizzle_precip:
            events.append("freezing_rain")
        elif "sleet" in symbol and has_real_precip:
            events.append("ice_pellets")
        elif "heavysnow" in symbol and gusts_ms >= 14.0 and has_real_precip:
            events.append("blizzard")
        elif "snow" in symbol and has_real_precip:
            events.append("snow")
        elif "heavyrain" in symbol and has_real_precip:
            events.append("downpour")
        elif "drizzle" in symbol and has_drizzle_precip:
            events.append("drizzle")
        elif "rain" in symbol and has_real_precip:
            events.append("rain")

    if "fog" in symbol:
        events.append("fog")

    if gusts_ms >= 15.0:
        events.append("wind")

    if temp is not None and temp <= 0.0:
        if ("freezing" in symbol and has_drizzle_precip) or (has_precip_chance and is_wet) or had_recent_moisture:
            events.append("black_ice")

    if temp is not None and temp >= 30.0:
        events.append("extreme_heat")

    return events


def send_telegram_message(text: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHANNEL_ID,
        "text": text,
        "parse_mode": "HTML"
    }
    resp_bytes = http_post_json(url, payload, retries=3)
    print("Telegram response:", resp_bytes.decode("utf-8"))


def main() -> None:
    now_kyiv = datetime.now(KYIV_TZ)
    print(f"Перевірка погоди для Тернополя на {now_kyiv.strftime('%Y-%m-%d %H:%M')} (Київ)")

    if is_quiet_hours(now_kyiv):
        print(f"Зараз тихі години ({QUIET_HOUR_START}:00–{QUIET_HOUR_END}:00). Відправку відкладено до ранку.")
        return

    state = load_state()
    rows = fetch_hourly_forecast()

    detected_events = {}
    horizon_24h = now_kyiv + timedelta(hours=24)
    horizon_48h = now_kyiv + timedelta(hours=48)
    last_wet_dt = None

    total_snow_48h = calc_48h_snow_cm(rows, now_kyiv, horizon_48h)

    max_prob_48h = 0
    max_precip_48h = 0.0
    max_gust_48h = 0.0
    min_temp_48h = None
    max_temp_48h = None

    for row in rows:
        dt = row["dt"]
        symbol = row["symbol"]
        prob = row["prob"]
        gust = row["gust"]
        temp = row["temp"]
        precip = row["precip"]

        is_wet = (precip >= 0.2) or (
            precip >= 0.1 and any(k in symbol for k in ("rain", "snow", "sleet", "drizzle"))
        )
        had_recent_moisture = (
            last_wet_dt is not None and (dt - last_wet_dt) <= timedelta(hours=6)
        )
        if is_wet:
            last_wet_dt = dt

        if dt <= now_kyiv or dt > horizon_48h:
            continue

        if prob is not None and prob > max_prob_48h:
            max_prob_48h = prob
        if precip > max_precip_48h:
            max_precip_48h = precip
        if gust is not None and gust > max_gust_48h:
            max_gust_48h = gust
        if temp is not None:
            min_temp_48h = temp if min_temp_48h is None else min(min_temp_48h, temp)
            max_temp_48h = temp if max_temp_48h is None else max(max_temp_48h, temp)

        matched = classify_row(row, is_wet, had_recent_moisture)

        for event_key in matched:
            max_horizon = horizon_48h if event_key in EVENTS_48H else horizon_24h
            if dt > max_horizon:
                continue

            if event_key not in detected_events:
                detected_events[event_key] = {
                    "dt": dt,
                    "prob": prob,
                    "gust": gust,
                    "temp": temp,
                    "snow_cm": total_snow_48h if event_key in SNOW_EVENTS else 0.0
                }
            elif (
                event_key == "extreme_heat"
                and temp is not None
                and dt.date() == detected_events[event_key]["dt"].date()
            ):
                current_max = detected_events[event_key]["temp"]
                if current_max is None or temp > current_max:
                    detected_events[event_key]["temp"] = temp

    print(
        f"Зведення за 48 год: макс. опади={round(max_precip_48h, 1)} мм/год, "
        f"імовірність={max_prob_48h}%, сніг за 48 год={round(total_snow_48h, 1)} см, "
        f"вітер до {round(max_gust_48h, 1)} м/с, темп. від {min_temp_48h}°C до {max_temp_48h}°C"
    )
    print(f"Знайдені події: {list(detected_events.keys()) if detected_events else 'немає'}")

    state_changed = False

    for event_key, info in detected_events.items():
        event_date_str = info["dt"].strftime("%Y-%m-%d")
        if state.get(event_key) == event_date_str:
            print(f"Подія '{event_key}' на {event_date_str} вже надсилалася, пропускаю.")
            continue

        tpl = WEATHER_TEMPLATES[event_key]
        when_str = format_approx_time(info["dt"], now_kyiv)

        detail_lines = [f"🕒 <b>Коли:</b> {when_str}"]

        if event_key in SNOW_EVENTS:
            detail_lines.append(f"❄️ <b>Очікується снігу:</b> {format_snow_amount(info['snow_cm'])}")
            if info["prob"] is not None:
                detail_lines.append(f"📊 <b>Імовірність:</b> {info['prob']}%")
        elif event_key == "wind" and info["gust"] is not None:
            detail_lines.append(f"🌬️ <b>Пориви вітру:</b> до {round(info['gust'])} м/с")
        elif event_key == "extreme_heat" and info["temp"] is not None:
            detail_lines.append(f"🌡️ <b>Температура:</b> до {format_temp(info['temp'])}")
        elif event_key == "black_ice" and info["temp"] is not None:
            detail_lines.append(f"🌡️ <b>Температура повітря:</b> {format_temp(info['temp'])}")
        elif event_key != "fog" and info["prob"] is not None:
            detail_lines.append(f"📊 <b>Імовірність:</b> {info['prob']}%")

        details_block = "\n".join(detail_lines)
        message = (
            f"<b>{tpl['header']}</b>\n\n"
            f"{tpl['text']}\n\n"
            f"<blockquote>{details_block}</blockquote>"
        )

        send_telegram_message(message)
        state[event_key] = event_date_str
        state_changed = True

    if state_changed:
        save_state(state)


if __name__ == "__main__":
    main()
