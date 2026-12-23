"""Schreibt das Ergebnis von scan.py als HTML-Seite.

Eine einzelne Datei ohne JavaScript und ohne Nachladen aus dem Internet: Sie lässt
sich auch in der Dateien-App des iPhones oder als Mail-Anhang öffnen.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

from report import fmt_day, fmt_duration, fmt_number, fmt_price
from search import CABINS

MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember")

# Häufige Umsteigeorte; die eigenen Flughäfen stehen unter "namen" in scan.json
HUBS = {
    "ADD": "Addis Abeba", "ALA": "Almaty", "AMS": "Amsterdam", "ARN": "Stockholm", "AUH": "Abu Dhabi", "BAH": "Bahrain",
    "BKK": "Bangkok", "CAI": "Kairo", "CAN": "Guangzhou", "CDG": "Paris", "CGO": "Zhengzhou", "CKG": "Chongqing",
    "CPH": "Kopenhagen", "CSX": "Changsha", "CTU": "Chengdu", "DLC": "Dalian", "DOH": "Doha", "DXB": "Dubai",
    "FOC": "Fuzhou", "FRA": "Frankfurt", "GYD": "Baku", "HEL": "Helsinki", "HGH": "Hangzhou", "HKG": "Hongkong",
    "HND": "Tokio", "ICN": "Seoul", "IST": "Istanbul", "KMG": "Kunming", "KWI": "Kuwait", "LHR": "London", "MCT": "Maskat",
    "MUC": "München", "NKG": "Nanjing", "NQZ": "Astana", "NRT": "Tokio", "PEK": "Peking", "PKX": "Peking-Daxing",
    "PVG": "Shanghai", "RUH": "Riad", "SAW": "Istanbul", "SHA": "Shanghai-Hongqiao", "SIN": "Singapur", "SVO": "Moskau",
    "SZX": "Shenzhen", "TAO": "Qingdao", "TAS": "Taschkent", "TBS": "Tiflis", "TFU": "Chengdu", "TPE": "Taipeh",
    "TSN": "Tianjin", "URC": "Ürümqi", "VIE": "Wien", "WAW": "Warschau", "WUH": "Wuhan", "XIY": "Xi’an", "XMN": "Xiamen",
    "ZRH": "Zürich",
}

STYLE = """
:root { color-scheme: light dark; --page:#f9f9f9; --card:#fff; --ink:#191919; --soft:#666; --grid:#e7e7e7;
  --axis:#c2c2c2; --all:#257de0; --direct:#f47230; --mark:#cce3fd; --link:#1757ac }
@media (prefers-color-scheme: dark) { :root { --page:#0b0b0b; --card:#191919; --ink:#efefef; --soft:#9c9c9c;
  --grid:#303030; --axis:#474747; --all:#338ced; --direct:#e76624; --mark:#0e3d7e; --link:#84b9f3 } }
* { box-sizing: border-box }
body { margin:0; background:var(--page); color:var(--ink); font:16px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif }
main { max-width:760px; margin:0 auto; padding:20px 16px 48px }
h1 { font-size:1.6rem; line-height:1.2; margin:0 0 6px; text-wrap:balance }
h2 { font-size:1.35rem; margin:40px 0 4px }
h3 { font-size:1rem; margin:28px 0 8px }
p { margin:6px 0 } a { color:var(--link) } .soft { color:var(--soft); font-size:.875rem }
nav { margin:12px 0 0 } nav a { margin-right:16px }
.month { background:var(--card); border-radius:12px; padding:14px 16px; margin:10px 0 }
.month h4 { margin:0; font-size:.875rem; font-weight:600; color:var(--soft) }
.head { display:flex; justify-content:space-between; align-items:baseline; gap:12px }
.price { font-size:1.5rem; font-weight:650; white-space:nowrap }
.route { font-weight:600 }
details { margin-top:6px } summary { cursor:pointer; color:var(--link); font-size:.875rem }
.legs { font-size:.875rem; margin:6px 0 0; padding:0; list-style:none } .legs li { margin:4px 0 }
.chart { background:var(--card); border-radius:12px; padding:14px 14px 10px }
.legend { display:flex; gap:2px 18px; font-size:.8125rem; color:var(--soft); margin-bottom:10px; flex-wrap:wrap }
.legend i { display:inline-block; width:16px; height:0; border-top:2px solid; vertical-align:middle; margin-right:6px }
.plot { position:relative; height:200px; margin:0 6px 22px 44px }
.plot svg { position:absolute; inset:0; width:100%; height:100%; overflow:visible }
.plot path, .plot line { vector-effect:non-scaling-stroke }
.tick, .mon { position:absolute; font-size:.75rem; color:var(--soft); white-space:nowrap }
.tick { right:calc(100% + 8px); transform:translateY(50%); font-variant-numeric:tabular-nums }
.mon { top:calc(100% + 5px) }
.dot { position:absolute; width:10px; height:10px; margin:-5px; border-radius:50%; border:2px solid var(--card) }
.hit { position:absolute; top:0; bottom:0 }
.scroll { overflow-x:auto; background:var(--card); border-radius:12px; padding:6px 0 }
table { border-collapse:collapse; width:100%; font-size:.8125rem; font-variant-numeric:tabular-nums }
th, td { padding:7px 6px; text-align:right; border-top:1px solid var(--grid); white-space:nowrap }
th:first-child, td:first-child { text-align:left; padding-left:14px; white-space:normal } td:last-child, th:last-child { padding-right:14px }
tr:first-child th { border-top:0 } th { font-weight:600; color:var(--soft) } tbody th { color:var(--ink); font-weight:500 }
.months table { font-size:.75rem } .months th, .months td { padding:7px 4px }
.months th:first-child { padding-left:14px } .months td:last-child, .months th:last-child { padding-right:10px }
.best { background:var(--mark); font-weight:650; border-radius:4px }
"""


def month_name(key: str, year: bool = True) -> str:
    """'2027-03' -> 'März 2027'"""
    name = MONTHS[int(key[5:7]) - 1]
    return f"{name} {key[:4]}" if year else name


def write_html(result: dict, path: Path) -> None:
    path.write_text(render_html(result), encoding="utf-8")


def render_html(result: dict) -> str:
    scope = result["umfang"]
    low, high = scope["naechte"]
    start, end = (date.fromisoformat(day) for day in scope["abflug"])
    people = "1 Person" if scope["personen"] == 1 else f"{scope['personen']} Personen"
    stops = {0: "nur direkt", 1: "höchstens 1 Umstieg"}.get(scope["umstiege_max"], f"höchstens {scope['umstiege_max']} Umstiege")
    done, planned = result["aufwand"]["geplant"]
    partial = "" if done == planned else (
        f'<p class="soft">Unvollständig: Google hat erst {done} von {planned} geplanten Seiten geliefert.</p>'
    )
    routes = len(scope["von"]) * len(scope["nach"])
    cabins = [cabin for cabin in scope["klassen"] if any(w["klasse"] == cabin for w in result["wochen"])]
    jump = "".join(f'<a href="#{cabin}">{CABINS[cabin]}</a>' for cabin in cabins) if len(cabins) > 1 else ""
    return f"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(result["titel"])}</title><style>{STYLE}</style></head><body><main>
<h1>{escape(result["titel"])}</h1>
<p class="soft">Hin- und Rückflug für {people}, Abflug {start:%d.%m.}–{end:%d.%m.%Y}, {low}–{high} Nächte, {stops}.
Preise von Google Flights, Stand {datetime.fromisoformat(result["stand"]):%d.%m.%Y, %H:%M} Uhr.</p>
{partial}<nav>{jump}</nav>
{"".join(_cabin(result, cabin) for cabin in cabins)}
<h3>So wurde gesucht</h3>
<p class="soft">Zuerst alle {routes} Strecken an {len(scope["vergleich"])} Terminen, dann die besten Strecken an einem Termin in
jeder Woche (Montag bis Donnerstag), zuletzt rund um den besten Termin jedes Monats alle Abflug- und Rückflugtage.
„Beste“ heißt günstig und zugleich schnell. An anderen Tagen kann es einzelne günstigere Flüge geben.
Die Preise ändern sich laufend. Vor dem Buchen auf der verlinkten Seite prüfen und mit Skyscanner oder Kayak
vergleichen, Online-Reisebüros sind oft günstiger.</p>
</main></body></html>
"""


def _cabin(result: dict, cabin: str) -> str:
    offers = [offer for offer in result["verbindungen"] if offer["klasse"] == cabin]
    months: dict[str, list[dict]] = {}
    for offer in offers:  # nach Bewertung sortiert
        months.setdefault(offer["monat"], []).append(offer)
    cards = "".join(_month_card(result, month, found) for month, found in months.items())
    best = f"<h3>Beste Verbindung je Abflugmonat</h3>{cards}" if cards else ""
    weeks = [week for week in result["wochen"] if week["klasse"] == cabin and week["alle"]]
    return f"""<section id="{cabin}"><h2>{CABINS[cabin]}</h2>
{best}
<h3>Günstigster Preis je Abflugwoche</h3>{_chart(result, weeks)}
<h3>Die besten Strecken je Monat</h3>{_best_routes(result, cabin)}
<h3>Alle Strecken im Vergleich</h3>{_comparison(result, cabin)}</section>
"""


def _month_card(result: dict, month: str, found: list[dict]) -> str:
    best = found[0]
    cheapest = min(found, key=lambda offer: offer["preis"])
    text = _offer(result, best)
    if cheapest["preis"] < best["preis"]:
        text += f"""<details><summary>Günstiger, aber länger: {fmt_price(cheapest["preis"])}</summary>
{_offer(result, cheapest)}</details>"""
    return f'<article class="month"><h4>{month_name(month)}</h4>{text}</article>'


def _offer(result: dict, offer: dict) -> str:
    out, back = date.fromisoformat(offer["hin"]), date.fromisoformat(offer["rueck"])
    stops = "direkt" if not offer["umstiege"] else f"mit Umstieg über {_via(result, offer)}"
    usual = offer.get("ueblich")
    usual_text = f", üblich {fmt_number(usual[0])}–{fmt_price(usual[1])}" if usual else ""
    legs = "".join(
        f"<li>{label} {escape(leg['abflug'])} → {escape(leg['ankunft'])}, {escape(leg['dauer'])}, "
        f"{escape(', '.join(leg['fluege']))}</li>"
        for label, leg in (("Hin", offer["hinflug"]), ("Rück", offer["rueckflug"]))
    )
    link = f'<a href="{escape(offer["link"])}">Bei Google Flights öffnen</a>' if offer.get("link") else ""
    return f"""<div class="head"><span class="route">{_place(result, offer["von"])} – {_place(result, offer["nach"])}</span>
<span class="price">{fmt_price(offer["preis"])}</span></div>
<p>{escape(offer["airlines"])}, {stops}</p>
<p class="soft">{fmt_day(out)} bis {fmt_day(back)} ({(back - out).days} Nächte), Reisezeit hin und zurück
{fmt_duration(offer["minuten"])}{usual_text}</p>
<details><summary>Flugzeiten</summary><ul class="legs">{legs}</ul></details><p>{link}</p>"""


def _via(result: dict, offer: dict) -> str:
    places = [code for leg in (offer["hinflug"], offer["rueckflug"]) for code in leg["via"]]
    return ", ".join(_place(result, code) for code in dict.fromkeys(places))


def _place(result: dict, code: str) -> str:
    return escape(result["namen"].get(code) or HUBS.get(code, code))


def _chart(result: dict, weeks: list[dict]) -> str:
    """Zwei Linien. Das SVG wird gestreckt, die Beschriftung liegt als HTML darüber und bleibt lesbar."""
    if not weeks:
        return ""
    first = date.fromisoformat(weeks[0]["woche"])
    count = (date.fromisoformat(weeks[-1]["woche"]) - first).days // 7 + 1
    prices = [week[kind]["preis"] for week in weeks for kind in ("alle", "direkt") if week[kind]]
    step = _tick_step(max(prices) - min(prices) or max(prices))
    bottom = math.floor(min(prices) / step) * step
    top = math.ceil(max(prices) / step) * step

    def x(week: dict) -> float:
        return 100 * ((date.fromisoformat(week["woche"]) - first).days // 7 + 0.5) / count

    def y(price: float) -> float:
        return 100 * (top - price) / (top - bottom)

    ticks = range(int(bottom), int(top) + 1, int(step))
    parts = [f'<span class="tick" style="bottom:{100 - y(t):.1f}%">{fmt_number(t)}</span>' for t in ticks]
    grid = "".join(f'<line x1="0" x2="100" y1="{y(t):.2f}" y2="{y(t):.2f}" stroke="var(--{"axis" if t == bottom else "grid"})"/>'
                   for t in ticks)
    lines, legend = "", {}
    for kind in ("direkt", "alle"):
        color = "var(--direct)" if kind == "direkt" else "var(--all)"
        known = [week for week in weeks if week[kind]]
        path, previous = "", None
        for week in known:
            day = date.fromisoformat(week["woche"])
            joined = previous and day - previous == timedelta(days=7)
            path += f'{"L" if joined else "M"}{x(week):.2f} {y(week[kind]["preis"]):.2f}'
            previous = day
        lines += f'<path d="{path}" stroke="{color}"/>'
        if known:
            low = min(known, key=lambda week: week[kind]["preis"])
            parts.append(f'<span class="dot" style="left:{x(low):.1f}%;top:{y(low[kind]["preis"]):.1f}%;background:{color}"></span>')
            label = "Günstigster Flug" if kind == "alle" else "Hinflug direkt"
            legend[kind] = f'<span><i style="color:{color}"></i>{label}, ab {fmt_price(low[kind]["preis"])}</span>'
    shown = set()
    for number in range(count):
        monday = first + timedelta(days=7 * number)
        middle = monday + timedelta(days=3)
        if middle.month not in shown:
            shown.add(middle.month)
            parts.append(f'<span class="mon" style="left:{100 * number / count:.1f}%">{MONTHS[middle.month - 1][:3]}</span>')
    rows = ""
    for week in weeks:
        text = f"Woche ab {fmt_day(date.fromisoformat(week['woche']))}"
        cells = [_week_cell(result, week[kind]) for kind in ("alle", "direkt")]
        hint = escape(f"{text}\nGünstigster: {cells[0]}\nHinflug direkt: {cells[1]}", quote=True)
        width = 100 / count
        parts.append(f'<span class="hit" style="left:{x(week) - width / 2:.2f}%;width:{width:.2f}%" title="{hint}"></span>')
        rows += f"<tr><th>{fmt_day(date.fromisoformat(week['woche']))[3:]}</th><td>{escape(cells[0])}</td><td>{escape(cells[1])}</td></tr>"
    return f"""<div class="chart"><div class="legend">{legend["alle"]}{legend.get("direkt", "")}</div>
<div class="plot"><svg viewBox="0 0 100 100" preserveAspectRatio="none" fill="none" stroke-width="2" stroke-linejoin="round"
 stroke-linecap="round" aria-hidden="true"><g stroke-width="1">{grid}</g>{lines}</svg>{"".join(parts)}</div>
<details><summary>Alle Wochen als Tabelle</summary><div class="scroll"><table><thead><tr><th>Woche ab</th>
<th>Günstigster Flug</th><th>Hinflug direkt</th></tr></thead><tbody>{rows}</tbody></table></div></details></div>"""


def _week_cell(result: dict, fare: dict | None) -> str:
    if not fare:
        return "–"
    names = result["namen"]
    return f"{fmt_price(fare['preis'])} {names.get(fare['von'], fare['von'])}–{names.get(fare['nach'], fare['nach'])}"


def _tick_step(span: float) -> int:
    """Runde Schrittweite für etwa vier Hilfslinien."""
    for step in (50, 100, 200, 250, 500, 1000, 2000):
        if span / step <= 4.5:
            return step
    return 5000


def _table(corner: str, columns: list[tuple[str, str]], prices: dict[tuple[str, str], float], rows: dict[str, str]) -> str:
    """Preistabelle, günstigste Zeile zuerst; der niedrigste Preis jeder Spalte ist markiert."""
    lowest = {key: min((p for (_, k), p in prices.items() if k == key), default=None) for key, _ in columns}
    order = sorted(rows, key=lambda row: min((p for (r, _), p in prices.items() if r == row), default=math.inf))
    body = ""
    for row in order:
        cells = ""
        for key, _ in columns:
            price = prices.get((row, key))
            mark = ' class="best"' if price and price == lowest[key] else ""
            cells += f"<td{mark}>{fmt_number(price) if price else '–'}</td>"
        body += f"<tr><th>{rows[row]}</th>{cells}</tr>"
    head = "".join(f"<th>{label}</th>" for _, label in columns)
    return f"""<div class="scroll"><table><thead><tr><th>{corner}</th>{head}</tr></thead><tbody>{body}</tbody></table></div>"""


def _best_routes(result: dict, cabin: str) -> str:
    entries = [entry for entry in result["strecken"] if entry["klasse"] == cabin]
    prices = {(" ".join(entry["strecke"]), entry["monat"]): entry["preis"] for entry in entries}
    rows = {" ".join(entry["strecke"]): f"{_place(result, entry['strecke'][0])}<br>– {_city(result, entry['strecke'][1])}"
            for entry in entries}
    months = [(month, month_name(month)[:3]) for month in sorted({entry["monat"] for entry in entries})]
    return f"""<div class="months">{_table("Strecke", months, prices, rows)}</div>
<p class="soft">Günstigster gefundener Preis in Euro je Abflugmonat, markiert ist der niedrigste jedes Monats.</p>"""


def _comparison(result: dict, cabin: str) -> str:
    scope = result["umfang"]
    prices = {tuple(entry["strecke"]): entry["preis"] for entry in result["vergleich"] if entry["klasse"] == cabin}
    rows = {code: _place(result, code) for code in scope["von"]}
    cities = [(city, _city(result, city)) for city in scope["nach"]]
    days = ", ".join(f"{day.day}.{day.month}." for day in map(date.fromisoformat, scope["vergleich"]))
    return _table("Ab", cities, prices, rows) + f"""
<p class="soft">Günstigster Preis in Euro an denselben Abflugtagen ({days}), markiert ist der niedrigste je Ziel.
– heißt: keine Verbindung mit Preis gefunden.</p>"""


def _city(result: dict, codes: str) -> str:
    """'BKK+DMK' -> 'Bangkok'; der erste Flughafen gibt der Stadt den Namen."""
    return _place(result, codes.split("+")[0])
