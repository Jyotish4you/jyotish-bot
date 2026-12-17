import os
import re
import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from jyotish_calc import build_jyotish_chart

app = FastAPI(title="Jyotish API for Leeloo.ai")


class LeelooChartRequest(BaseModel):
    birth_date: str = ""
    birth_time: str = ""
    birth_city: str = ""
    PERSON_ID: str = ""
    person_id: str = ""


def normalize_date(raw_date: str) -> str:
    s = raw_date.strip()
    # Поддержка форматов ДД.ММ.ГГГГ и ДД/ММ/ГГГГ
    for sep in (".", "/", "-"):
        parts = s.split(sep)
        if len(parts) == 3:
            if len(parts[0]) == 4:
                return f"{parts[0]}-{int(parts[1]):02d}-{int(parts[2]):02d}"
            return f"{int(parts[2]):04d}-{int(parts[1]):02d}-{int(parts[0]):02d}"
    return s


def normalize_time(raw_time: str) -> str:
    s = raw_time.strip().replace(".", ":")
    parts = s.split(":")
    if len(parts) >= 2:
        return f"{int(parts[0]):02d}:{int(parts[1]):02d}"
    return s


CITY_COORDS_FALLBACK = {
    "апатиты": (67.58267, 33.41339),
}


def build_city_candidates(raw_city: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (raw_city or "").strip())
    if not cleaned:
        return []

    candidates = [cleaned]

    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    if len(parts) >= 2:
        pair = f"{parts[0]}, {parts[1]}"
        if pair not in candidates:
            candidates.append(pair)
    if parts and parts[0] not in candidates:
        candidates.append(parts[0])

    return candidates


def format_planet(p_name: str, p: dict) -> str:
    retro = "R" if p["ретроградность"] else ""
    return f"{p['знак']} {p['градус']}{retro}, {p['дом']} дом, накшатра {p['накшатра']}"


def push_to_leeloo(person_id: str, result_payload: dict) -> dict:
    token = (os.environ.get("LEELOO_API_TOKEN") or "").strip()
    clean_id = (person_id or "").strip()
    if not token or not clean_id:
        print(
            "LEELOO_SKIPPED:",
            {"has_token": bool(token), "person_id": clean_id},
            flush=True,
        )
        return {"skipped": True, "reason": "missing token or person_id"}

    field_names = [
        "chart_status",
        "lagna_info",
        "moon_info",
        "sun_info",
        "mars_info",
        "mercury_info",
        "jupiter_info",
        "venus_info",
        "saturn_info",
        "rahu_info",
        "ketu_info",
        "dasha_current",
    ]

    custom_fields = []
    for name in field_names:
        if name in result_payload and result_payload[name] is not None:
            val_str = str(result_payload[name])
            if len(val_str) > 255:
                print(
                    f"LEELOO_TRUNCATED: {name} length {len(val_str)} > 255",
                    flush=True,
                )
                val_str = val_str[:255]
            custom_fields.append({
                "type": "KEYWORD",
                "name": name,
                "value": val_str,
            })

    url = f"https://api.leeloo.ai/api/v2/people/{clean_id}"
    headers = {
        "X-Leeloo-AuthToken": token,
        "Content-Type": "application/json",
    }
    body = {"custom_fields": custom_fields}

    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.put(url, headers=headers, json=body)
        print("LEELOO_PUT:", resp.status_code, resp.text[:500], flush=True)
        return {
            "status_code": resp.status_code,
            "ok": 200 <= resp.status_code < 300,
            "response_text": resp.text[:500],
        }
    except Exception as e:
        print("LEELOO_ERROR:", str(e), flush=True)
        return {"ok": False, "error": str(e)}


@app.post("/leeloo/calculate")
def calculate_for_leeloo(req: LeelooChartRequest):
    print("INCOMING:", req.model_dump(), flush=True)
    raw_time = (req.birth_time or "").strip().lower()
    unknown_markers = ("", "не знаю", "неизвестно", "хз", "не помню", "нет")
    resolved_person_id = (req.PERSON_ID or req.person_id or "").strip()

    if raw_time in unknown_markers:
        req_msg = "Требуется уточнение по дате/городу"
        payload = {
            "chart_status": "need_rectification",
            "lagna_info": "Не определена (требуется ректификация)",
            "moon_info": req_msg,
            "sun_info": "Требуется уточнение",
            "mars_info": req_msg,
            "mercury_info": req_msg,
            "jupiter_info": req_msg,
            "venus_info": req_msg,
            "saturn_info": req_msg,
            "rahu_info": req_msg,
            "ketu_info": req_msg,
            "dasha_current": "Требуется точное время рождения",
        }
        leeloo_sync = push_to_leeloo(resolved_person_id, payload)
        return {**payload, "leeloo_sync": leeloo_sync}

    try:
        iso_date = normalize_date(req.birth_date)
        hh_mm = normalize_time(req.birth_time)
        candidates = build_city_candidates(req.birth_city)
        if not candidates:
            raise ValueError("Не указан город рождения")

        data = None
        last_err = None
        for city_query in candidates:
            try:
                data = build_jyotish_chart(
                    birth_date=iso_date,
                    birth_time=hh_mm,
                    city=city_query,
                )
                break
            except Exception as err:
                last_err = err
                continue

        if data is None:
            lowered_city = req.birth_city.strip().lower()
            for key, coords in CITY_COORDS_FALLBACK.items():
                if key in lowered_city:
                    print("CITY_COORDS_USED:", key, coords, flush=True)
                    data = build_jyotish_chart(
                        birth_date=iso_date,
                        birth_time=hh_mm,
                        lat=coords[0],
                        lon=coords[1],
                    )
                    break

        if data is None:
            raise last_err or ValueError(f"Не удалось рассчитать карту для города: {req.birth_city}")
    except Exception as e:
        print("CALC_ERROR:", repr(e), flush=True)
        raise HTTPException(status_code=400, detail=f"Ошибка расчета: {e}")

    lagna = data["лагна"]
    moon = data["планеты"]["Луна"]
    sun = data["планеты"]["Солнце"]
    planets = data["планеты"]
    cur_d = data["вимшоттари_даша"]["текущий_период"]

    other_planets = []
    for p_name in ("Марс", "Меркурий", "Юпитер", "Венера", "Сатурн", "Раху", "Кету"):
        p = planets[p_name]
        retro = "R" if p["ретроградность"] else ""
        other_planets.append(
            f"{p_name}: {p['знак']} {p['градус']}{retro}, {p['дом']} дом, накшатра {p['накшатра']}"
        )

    dasha_str = (
        f"Махадаша {cur_d['махадаша']} (до {cur_d['махадаша_до']}), "
        f"Антардаша {cur_d['антардаша']} ({cur_d['антардаша_с']} — {cur_d['антардаша_до']})"
        if cur_d else "Не определен"
    )

    lagna_lord = lagna.get("управитель_знака")
    lagna_lord_part = f" (Лагнеш: {lagna_lord})" if lagna_lord else ""

    payload = {
        "chart_status": "ok",
        "debug_tz": data["исходные_данные"]["часовой_пояс"],
        "debug_coords": str(data["исходные_данные"]["координаты"]),
        "debug_utc": f"{data['исходные_данные']['дата_местная']} {data['исходные_данные']['время_местное']}",
        "lagna_info": (
            f"{lagna['знак']} {lagna['градус']}{lagna_lord_part}, "
            f"накшатра {lagna['накшатра']} (пада {lagna['пада']}, упр. накшатры {lagna['управитель_накшатры']})"
        ),
        "moon_info": f"{moon['знак']} {moon['градус']}, {moon['дом']} дом, накшатра {moon['накшатра']} (пада {moon['пада']})",
        "sun_info": f"{sun['знак']} {sun['градус']}, {sun['дом']} дом, накшатра {sun['накшатра']}",
        "mars_info": format_planet("Марс", planets["Марс"]),
        "mercury_info": format_planet("Меркурий", planets["Меркурий"]),
        "jupiter_info": format_planet("Юпитер", planets["Юпитер"]),
        "venus_info": format_planet("Венера", planets["Венера"]),
        "saturn_info": format_planet("Сатурн", planets["Сатурн"]),
        "rahu_info": format_planet("Раху", planets["Раху"]),
        "ketu_info": format_planet("Кету", planets["Кету"]),
        "planets_summary": " | ".join(other_planets),
        "dasha_current": dasha_str,
    }

    leeloo_sync = push_to_leeloo(resolved_person_id, payload)
    return {**payload, "leeloo_sync": leeloo_sync}
