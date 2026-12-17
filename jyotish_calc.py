from functools import lru_cache
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import swisseph as swe
from geopy.geocoders import ArcGIS, Nominatim
from timezonefinder import TimezoneFinder

SIGNS = [
    "Овен", "Телец", "Близнецы", "Рак", "Лев", "Дева",
    "Весы", "Скорпион", "Стрелец", "Козерог", "Водолей", "Рыбы"
]

SIGN_LORDS = {
    "Овен": "Марс",
    "Телец": "Венера",
    "Близнецы": "Меркурий",
    "Рак": "Луна",
    "Лев": "Солнце",
    "Дева": "Меркурий",
    "Весы": "Венера",
    "Скорпион": "Марс",
    "Стрелец": "Юпитер",
    "Козерог": "Сатурн",
    "Водолей": "Сатурн",
    "Рыбы": "Юпитер",
}

NAKSHATRAS = [
    "Ашвини", "Бхарани", "Криттика", "Рохини", "Мригашира", "Ардра",
    "Пунарвасу", "Пушья", "Ашлеша", "Магха", "Пурва Пхалгуни", "Уттара Пхалгуни",
    "Хаста", "Читра", "Свати", "Вишакха", "Анурадха", "Джьештха",
    "Мула", "Пурва Ашадха", "Уттара Ашадха", "Шравана", "Дхаништха", "Шатабхиша",
    "Пурва Бхадрапада", "Уттара Бхадрапада", "Ревати"
]

DASHA_ORDER = ["Кету", "Венера", "Солнце", "Луна", "Марс", "Раху", "Юпитер", "Сатурн", "Меркурий"]
DASHA_YEARS = {
    "Кету": 7, "Венера": 20, "Солнце": 6, "Луна": 10, "Марс": 7,
    "Раху": 18, "Юпитер": 16, "Сатурн": 19, "Меркурий": 17
}

PLANETS = {
    "Солнце": swe.SUN,
    "Луна": swe.MOON,
    "Марс": swe.MARS,
    "Меркурий": swe.MERCURY,
    "Юпитер": swe.JUPITER,
    "Венера": swe.VENUS,
    "Сатурн": swe.SATURN,
    "Раху": swe.TRUE_NODE,
}

DAYS_PER_YEAR = 365.25
_TF = TimezoneFinder()


def format_deg(deg: float) -> str:
    d = int(deg)
    m = int((deg - d) * 60)
    if m == 60:
        d += 1
        m = 0
    return f"{d:02d}°{m:02d}'"


def get_nakshatra_info(lon_deg: float) -> dict:
    nak_span = 360.0 / 27.0
    nak_idx = int(lon_deg // nak_span) % 27
    rem_in_nak = lon_deg % nak_span
    pada = int(rem_in_nak // (nak_span / 4.0)) + 1
    lord = DASHA_ORDER[nak_idx % 9]
    return {
        "накшатра": NAKSHATRAS[nak_idx],
        "пада": pada,
        "управитель_накшатры": lord
    }


def _build_query_variants(raw_city: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (raw_city or "").strip())
    if not cleaned:
        return []

    cleaned = re.sub(r"[’ʼ`´]", "'", cleaned)

    no_prefixes = re.sub(
        r"\b(г\.?|город|м\.?|місто|пгт|смт|пос\.?|посёлок|поселок|с\.?|село|дер\.?|деревня|р-н|район|обл\.?|область|край|респ\.?|республика)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    no_prefixes = re.sub(r"\s*,\s*", ", ", no_prefixes)
    no_prefixes = re.sub(r"(,\s*){2,}", ", ", no_prefixes).strip(" ,")

    variants: list[str] = []
    for candidate in (cleaned, no_prefixes):
        if candidate and candidate not in variants:
            variants.append(candidate)

        parts = [p.strip() for p in candidate.split(",") if p.strip()]
        if len(parts) >= 2:
            pair = f"{parts[0]}, {parts[1]}"
            if pair not in variants:
                variants.append(pair)
            city_country = f"{parts[0]}, {parts[-1]}"
            if city_country not in variants:
                variants.append(city_country)
        if parts and parts[0] not in variants:
            variants.append(parts[0])

    return variants


@lru_cache(maxsize=1024)
def _geocode_city(city: str) -> tuple[float, float]:
    queries = _build_query_variants(city)
    if not queries:
        raise ValueError("Не указан город рождения.")

    arcgis = ArcGIS(user_agent="jyotish_bot_geocoder", timeout=8)
    for q in queries:
        for lang in ("uk", None):
            try:
                location = arcgis.geocode(q, language=lang) if lang else arcgis.geocode(q)
                if location:
                    return float(location.latitude), float(location.longitude)
            except Exception:
                continue

    nominatim = Nominatim(user_agent="jyotish_bot_leeloo_v1", timeout=8)
    for q in queries:
        for lang in ("uk", None):
            try:
                location = nominatim.geocode(q, language=lang) if lang else nominatim.geocode(q)
                if location:
                    return float(location.latitude), float(location.longitude)
            except Exception:
                continue

    raise ValueError(f"Город '{city}' не найден. Уточните населенный пункт.")


def resolve_location(city: str | None = None, lat: float | None = None, lon: float | None = None) -> tuple[float, float, str]:
    if lat is None or lon is None:
        if not city:
            raise ValueError("Необходимо указать название города или координаты (lat, lon).")
        lat, lon = _geocode_city(city.strip())

    tz_name = _TF.timezone_at(lat=lat, lng=lon)
    if not tz_name:
        raise ValueError("Не удалось определить часовой пояс по координатам.")
    return lat, lon, tz_name


def calculate_vimshottari(moon_lon: float, birth_utc: datetime) -> dict:
    nak_span = 360.0 / 27.0
    nak_idx = int(moon_lon // nak_span) % 27
    start_lord_idx = nak_idx % 9
    elapsed_fraction = (moon_lon % nak_span) / nak_span

    first_lord = DASHA_ORDER[start_lord_idx]
    elapsed_days = DASHA_YEARS[first_lord] * elapsed_fraction * DAYS_PER_YEAR
    md_start = birth_utc - timedelta(days=elapsed_days)

    now_utc = datetime.now(timezone.utc)
    mahadashas = []
    current_period = None

    for i in range(9):
        md_lord = DASHA_ORDER[(start_lord_idx + i) % 9]
        md_years = DASHA_YEARS[md_lord]
        md_end = md_start + timedelta(days=md_years * DAYS_PER_YEAR)

        ad_start = md_start
        for j in range(9):
            ad_lord = DASHA_ORDER[(start_lord_idx + i + j) % 9]
            ad_years = md_years * (DASHA_YEARS[ad_lord] / 120.0)
            ad_end = ad_start + timedelta(days=ad_years * DAYS_PER_YEAR)

            if ad_start <= now_utc < ad_end:
                current_period = {
                    "махадаша": md_lord,
                    "махадаша_до": md_end.strftime("%Y-%m-%d"),
                    "антардаша": ad_lord,
                    "антардаша_с": ad_start.strftime("%Y-%m-%d"),
                    "антардаша_до": ad_end.strftime("%Y-%m-%d"),
                }
            ad_start = ad_end

        if md_end >= birth_utc:
            mahadashas.append({
                "планета": md_lord,
                "начало": max(md_start, birth_utc).strftime("%Y-%m-%d"),
                "окончание": md_end.strftime("%Y-%m-%d")
            })
        md_start = md_end

    return {
        "текущий_период": current_period,
        "все_махадаши": mahadashas
    }


def build_jyotish_chart(
    birth_date: str,  # Формат: "YYYY-MM-DD"
    birth_time: str,  # Формат: "HH:MM"
    city: str | None = None,
    lat: float | None = None,
    lon: float | None = None
) -> dict:
    lat, lon, tz_name = resolve_location(city=city, lat=lat, lon=lon)

    naive_dt = datetime.strptime(f"{birth_date} {birth_time}", "%Y-%m-%d %H:%M")
    tz = ZoneInfo(tz_name)
    local_dt = naive_dt.replace(tzinfo=tz, fold=0)
    utc_dt = local_dt.astimezone(timezone.utc)
    utc_offset = local_dt.strftime("%z")

    hour_decimal = utc_dt.hour + utc_dt.minute / 60.0 + utc_dt.second / 3600.0
    jd_ut = swe.julday(utc_dt.year, utc_dt.month, utc_dt.day, hour_decimal)

    swe.set_sid_mode(swe.SIDM_LAHIRI)
    ayanamsa = swe.get_ayanamsa_ut(jd_ut)

    # Расчет Лагны (Асцендента) с защитой для высоких широт
    try:
        _, ascmc = swe.houses(jd_ut, lat, lon, b"P")
        asc_tropical = ascmc[0]
    except Exception:
        try:
            _, ascmc = swe.houses(jd_ut, lat, lon, b"O")
            asc_tropical = ascmc[0]
        except Exception:
            _, ascmc, _ = swe.houses_armc(0.0, lat, 23.44, b"O")
            asc_tropical = ascmc[0]

    lagna_lon = (asc_tropical - ayanamsa) % 360.0
    lagna_sign_idx = int(lagna_lon // 30)
    lagna_sign_name = SIGNS[lagna_sign_idx]
    lagna_lord = SIGN_LORDS[lagna_sign_name]

    chart_planets = {}
    moon_lon = 0.0

    for name, pid in PLANETS.items():
        xx, _ = swe.calc_ut(jd_ut, pid, swe.FLG_SIDEREAL | swe.FLG_SPEED)
        lon_deg = xx[0] % 360.0
        speed = xx[3]

        if name == "Луна":
            moon_lon = lon_deg

        sign_idx = int(lon_deg // 30)
        house = (sign_idx - lagna_sign_idx) % 12 + 1
        is_retro = True if name == "Раху" else (speed < 0 and name not in ("Солнце", "Луна"))

        chart_planets[name] = {
            "знак": SIGNS[sign_idx],
            "градус": format_deg(lon_deg % 30.0),
            "дом": house,
            "ретроградность": is_retro,
            **get_nakshatra_info(lon_deg)
        }

    rahu_xx, _ = swe.calc_ut(jd_ut, swe.TRUE_NODE, swe.FLG_SIDEREAL)
    ketu_lon = (rahu_xx[0] + 180.0) % 360.0
    ketu_sign_idx = int(ketu_lon // 30)
    chart_planets["Кету"] = {
        "знак": SIGNS[ketu_sign_idx],
        "градус": format_deg(ketu_lon % 30.0),
        "дом": (ketu_sign_idx - lagna_sign_idx) % 12 + 1,
        "ретроградность": True,
        **get_nakshatra_info(ketu_lon)
    }

    dashas = calculate_vimshottari(moon_lon, utc_dt)

    return {
        "исходные_данные": {
            "дата_местная": birth_date,
            "время_местное": birth_time,
            "часовой_пояс": f"{tz_name} (UTC{utc_offset[:3]}:{utc_offset[3:]})",
            "координаты": {"lat": round(lat, 4), "lon": round(lon, 4)},
            "система": "Джйотиш (Сидерический, Лахири, Знак=Дом)"
        },
        "лагна": {
            "знак": lagna_sign_name,
            "градус": format_deg(lagna_lon % 30.0),
            "управитель_знака": lagna_lord,
            **get_nakshatra_info(lagna_lon)
        },
        "планеты": chart_planets,
        "вимшоттари_даша": dashas
    }


if __name__ == "__main__":
    result = build_jyotish_chart(
        birth_date="1983-08-12",
        birth_time="07:15",
        city="Апатиты"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
