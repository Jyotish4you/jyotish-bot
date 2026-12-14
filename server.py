from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from jyotish_calc import build_jyotish_chart

app = FastAPI(title="Jyotish API for Leeloo.ai")


class LeelooChartRequest(BaseModel):
    birth_date: str = ""
    birth_time: str = ""
    birth_city: str = ""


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


def format_planet(p_name: str, p: dict) -> str:
    retro = "R" if p["ретроградность"] else ""
    return f"{p['знак']} {p['градус']}{retro}, {p['дом']} дом, накшатра {p['накшатра']}"


@app.post("/leeloo/calculate")
def calculate_for_leeloo(req: LeelooChartRequest):
    raw_time = (req.birth_time or "").strip().lower()
    unknown_markers = ("", "не знаю", "неизвестно", "хз", "не помню", "нет")

    if raw_time in unknown_markers:
        req_msg = "Требуется уточнение по дате/городу"
        return {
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
            "planets_summary": "Точная сетка домов недоступна без времени рождения",
            "dasha_current": "Требуется точное время рождения"
        }

    try:
        iso_date = normalize_date(req.birth_date)
        hh_mm = normalize_time(req.birth_time)
        data = build_jyotish_chart(
            birth_date=iso_date,
            birth_time=hh_mm,
            city=req.birth_city.strip()
        )
    except Exception as e:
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

    return {
        "chart_status": "ok",
        "debug_tz": data["исходные_данные"]["часовой_пояс"],
        "debug_coords": str(data["исходные_данные"]["координаты"]),
        "debug_utc": f"{data['исходные_данные']['дата_местная']} {data['исходные_данные']['время_местное']}",
        "lagna_info": f"{lagna['знак']} {lagna['градус']}, накшатра {lagna['накшатра']} (пада {lagna['пада']}, упр. {lagna['управитель_накшатры']})",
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
        "dasha_current": dasha_str
    }
