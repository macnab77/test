#!/usr/bin/env python3
"""Preis-Scan über viele Monate: fester Ablauf ohne KI, gesteuert über scan.json.

  python3 scan.py             scannt und schreibt den Bericht ergebnis/index.html
  python3 scan.py --plan      zeigt nur, wie viele Seitenabrufe das werden
  python3 scan.py --bericht   schreibt den Bericht aus den schon geladenen Seiten neu

flugsuche.py prüft einen kurzen Zeitraum vollständig. Für ein halbes Jahr wären das
Zehntausende Abrufe, deshalb sucht der Scan in Stufen. Eine Strecke ist dabei ein
Abflughafen mit einer Zielstadt, deren Flughäfen zusammen abgefragt werden.
  1. Überblick: alle Strecken an denselben drei Terminen.
  2. Wochen: die sechs besten Strecken an einem Termin in jeder Woche.
  3. Feinsuche: rund um den besten Termin jedes Monats alle Aufenthaltslängen und
     Abflugtage.
  4. Details: Rückflug, Uhrzeiten und Link der besten Verbindungen jedes Monats.

Die Seiten werden nacheinander geladen, und das Tempo passt sich an, wenn Google
bremst. Alles Geladene steht in ergebnis/seiten.jsonl: Ein abgebrochener Scan macht
innerhalb von zwei Tagen dort weiter.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from itertools import chain, product
from pathlib import Path

from report import StatusLine, fmt_day, fmt_duration, fmt_price, journey_to_dict
from scan_report import write_html
from search import CABINS, DEFAULT_TIME_VALUE, SearchError, SearchRequest, parse_airports, parse_cabin, rank_offers

HERE = Path(__file__).resolve().parent

CACHE_HOURS = 48  # so lange gelten geladene Seiten als aktuell
COMPARED_DATES = 3  # an so vielen Terminen werden alle Strecken verglichen
BEST_ROUTES = 6  # so viele Strecken je Klasse werden danach jede Woche geprüft
MIN_WAIT, MAX_WAIT = 3.0, 60.0  # Pause zwischen zwei Abrufen in Sekunden
# Wartezeit nach dem 1., 2., … Fehlschlag in Folge. Einzelne Aussetzer sind normal,
# erst mehrere hintereinander heißen, dass Google bremst. Danach bricht der Scan ab.
PAUSES = (3, 30, 60, 120, 240, 300, 300, 300, 300)


@dataclass
class ScanConfig:
    title: str
    origins: list[str]
    destinations: list[tuple[str, ...]]  # je Stadt die Flughäfen
    depart_from: date
    depart_to: date
    min_nights: int
    max_nights: int
    cabins: list[str]
    adults: int = 1
    max_stops: int = 1
    names: dict[str, str] = field(default_factory=dict)  # Code -> Anzeigename

    def request(self, query: Query) -> SearchRequest:
        route = query.route
        return SearchRequest(
            [route.origin], list(route.city), query.out, query.out, query.back, query.back,
            cabin=route.cabin, adults=self.adults, max_stops=self.max_stops,
        )


@dataclass(frozen=True)
class Route:
    """Abflughafen, Flughäfen der Zielstadt und Klasse."""

    cabin: str
    origin: str
    city: tuple[str, ...]


@dataclass(frozen=True)
class Query:
    """Ein Seitenabruf: eine Strecke an einem Termin."""

    route: Route
    out: date
    back: date


@dataclass(frozen=True)
class Fare:
    """Ein Hinflug mit dem günstigsten Gesamtpreis für Hin und Rück."""

    query: Query
    price: float
    minutes: int  # Reisezeit des Hinflugs; der Rückflug ist erst in den Details bekannt
    stops: int
    origin: str
    destination: str
    airlines: str

    @property
    def route(self) -> Route:
        return self.query.route

    @property
    def cabin(self) -> str:
        return self.route.cabin

    @property
    def day(self) -> date:
        return self.query.out

    @property
    def month(self) -> str:
        return f"{self.query.out:%Y-%m}"

    @property
    def week(self) -> date:
        """Montag der Abflugwoche."""
        return self.query.out - timedelta(days=self.query.out.weekday())

    @property
    def score(self) -> float:
        """Preis + Zeitwert × Reisezeit, als dauerte der Rückflug so lange wie der Hinflug."""
        return self.price + DEFAULT_TIME_VALUE[self.cabin] * 2 * self.minutes / 60


def load_config(path: Path, today: date) -> ScanConfig:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        config = ScanConfig(
            title=raw["titel"],
            origins=parse_airports(raw["von"]),
            destinations=[tuple(parse_airports(city)) for city in raw["nach"]],
            # Bei wiederholten Scans rückt der Anfang mit: Vergangene Tage entfallen.
            depart_from=max(date.fromisoformat(raw["abflug_von"]), today + timedelta(days=1)),
            depart_to=date.fromisoformat(raw["abflug_bis"]),
            min_nights=int(raw["naechte_min"]),
            max_nights=int(raw["naechte_max"]),
            cabins=[parse_cabin(name) for name in raw["klassen"]],
            adults=int(raw.get("personen", 1)),
            max_stops=int(raw.get("umstiege_max", 1)),
            names=raw.get("namen", {}),
        )
    except FileNotFoundError:
        raise SearchError(f"{path.name} fehlt – scan.beispiel.json kopieren und anpassen.") from None
    except KeyError as error:
        raise SearchError(f"In {path.name} fehlt die Angabe {error}.") from None
    except (TypeError, ValueError) as error:
        raise SearchError(f"{path.name} ist fehlerhaft: {error}") from None
    if config.depart_to < config.depart_from:
        raise SearchError(f"Der Abflugzeitraum in {path.name} ist vorbei oder endet vor seinem Beginn.")
    if not 0 <= config.min_nights <= config.max_nights:
        raise SearchError("naechte_min und naechte_max passen nicht zusammen.")
    return config


# --- Welche Termine werden geprüft? ------------------------------------------

def all_routes(config: ScanConfig) -> list[Route]:
    return [Route(*parts) for parts in product(config.cabins, config.origins, config.destinations)]


def week_dates(config: ScanConfig) -> list[tuple[date, date]]:
    """Je Woche ein Termin, montags bis donnerstags und mit wechselnder Aufenthaltslänge."""
    pairs = []
    for week in range((config.depart_to - config.depart_from).days // 7 + 1):
        start = config.depart_from + timedelta(days=7 * week)
        weekday = (1, 3, 0, 2)[week % 4]  # Di, Do, Mo, Mi
        out = start + timedelta(days=(weekday - start.weekday()) % 7)
        stays = range(config.min_nights, config.max_nights + 1)
        midweek = [n for n in stays if (out + timedelta(days=n)).weekday() < 4] or stays
        if out <= config.depart_to:
            pairs.append((out, out + timedelta(days=midweek[week % len(midweek)])))
    return pairs


def compared_dates(config: ScanConfig) -> list[tuple[date, date]]:
    """Gleichmäßig über den Zeitraum verteilte Termine, an denen alle Strecken verglichen werden."""
    pairs = week_dates(config)
    if len(pairs) <= COMPARED_DATES:
        return pairs
    return [pairs[len(pairs) * (2 * part + 1) // (2 * COMPARED_DATES)] for part in range(COMPARED_DATES)]


def overview_queries(config: ScanConfig) -> list[Query]:
    return [Query(route, *pair) for pair in compared_dates(config) for route in all_routes(config)]


def weekly_queries(config: ScanConfig, overview: list[Fare]) -> list[Query]:
    """Die besten Strecken an allen übrigen Wochenterminen, zuerst jede vierte Woche."""
    pairs = [pair for pair in week_dates(config) if pair not in compared_dates(config)]
    pairs = pairs[2::4] + pairs[0::4] + pairs[1::2]  # so taugt auch ein abgebrochener Scan zum Vergleich der Monate
    return [Query(route, *pair) for pair in pairs for route in best_routes(overview)]


def best_routes(overview: list[Fare]) -> list[Route]:
    """Je Klasse die Strecken, die im Mittel am wenigsten hinter der besten Strecke desselben Termins liegen."""
    gaps: dict[Route, list[float]] = {}
    for found in group(overview, "cabin", "day").values():
        best = min(fare.score for fare in found)
        for (route,), fares in group(found, "route").items():
            gaps.setdefault(route, []).append(min(fare.score for fare in fares) - best)
    ranked = sorted(gaps, key=lambda route: sum(gaps[route]) / len(gaps[route]))
    return [route for (cabin,) in group(overview, "cabin")
            for route in [r for r in ranked if r.cabin == cabin][:BEST_ROUTES]]


def fine_queries(config: ScanConfig, fares: list[Fare]) -> list[Query]:
    """Rund um den besten Termin jedes Monats: alle Rückflugtage zum Abflugtag und umgekehrt."""
    queries = {}
    for found in group(fares, "cabin", "month").values():
        best = min(found, key=lambda fare: fare.score).query
        for nights in map(timedelta, range(config.min_nights, config.max_nights + 1)):
            for pair in ((best.out, best.out + nights), (best.back - nights, best.back)):
                if config.depart_from <= pair[0] <= config.depart_to:
                    queries[Query(best.route, *pair)] = None
    return list(queries)


def detail_queries(fares: list[Fare]) -> list[Query]:
    """Je Klasse und Monat die besten Termine nach Bewertung und Preis, dazu der beste Direktflug."""
    queries = {}
    for found in group(fares, "cabin", "month").values():
        direct = [fare for fare in found if not fare.stops]
        for choice, key in ((found, "score"), (found, "price"), (direct, "price")):
            if choice:
                queries[min(choice, key=lambda f: (getattr(f, key), f.minutes)).query] = None
    return list(queries)


def group(fares: Iterable[Fare], *names: str) -> dict[tuple, list[Fare]]:
    groups: dict[tuple, list[Fare]] = {}
    for fare in fares:
        groups.setdefault(tuple(getattr(fare, name) for name in names), []).append(fare)
    return groups


def plan(config: ScanConfig, cache: Cache) -> tuple[list[Query], list[Query], list[Query]]:
    """Überblick, Wochen und Feinsuche, soweit sie nach den geladenen Seiten feststehen.

    Jede Stufe hängt nur von den vorigen ab. Deshalb kommt ein neuer Start auf
    dieselben Termine und lädt nur nach, was fehlt.
    """
    overview = overview_queries(config)
    weekly = weekly_queries(config, cache.fares(overview))
    return overview, weekly, fine_queries(config, cache.fares(overview + weekly))


def most_pages(config: ScanConfig) -> int:
    """Obergrenze für die Zahl der Seitenabrufe, ohne Wiederholungen."""
    pairs, compared = week_dates(config), len(compared_dates(config))
    routes = len(config.origins) * len(config.destinations)
    months = len({f"{out:%Y-%m}" for out, _ in pairs})
    fine = 2 * (config.max_nights - config.min_nights)
    details = 3 * 3  # bis zu drei Termine mit je drei Abrufen
    return len(config.cabins) * (
        routes * compared + min(BEST_ROUTES, routes) * (len(pairs) - compared) + months * (fine + details)
    )


# --- Abrufe ------------------------------------------------------------------

class Fetcher:
    """Lädt Seiten nacheinander und passt das Tempo an, wenn Google bremst."""

    def __init__(self, say: Callable[[str], None], sleep: Callable[[float], None] = time.sleep):
        self.say = say
        self.sleep = sleep
        self.wait = MIN_WAIT
        self.pages = 0
        self.failures = 0  # in Folge

    def get(self, load: Callable[[], object]):
        """Ergebnis von load() – oder None, wenn die Seite auch im dritten Versuch nicht kommt."""
        for _ in range(3):
            self.sleep(self.wait)
            self.pages += 1
            try:
                result = load()
            except SearchError as error:
                self.failures += 1
                if self.failures > len(PAUSES):
                    raise SearchError(f"{error} Der Zwischenstand ist gespeichert, ein neuer Start macht dort weiter.") from error
                pause = PAUSES[self.failures - 1]
                if self.failures > 1:
                    self.wait = min(MAX_WAIT, self.wait * 2)
                    self.say(f"Google bremst, weiter in {pause} s")
                self.sleep(pause)
            else:
                self.failures = 0
                self.wait = max(MIN_WAIT, self.wait * 0.9)
                return result
        return None


class Cache:
    """Zwischenspeicher: eine Zeile je geladener Seite bzw. je Termin mit Details."""

    def __init__(self, path: Path, config: ScanConfig, now: datetime | None = None):
        self.path = path
        self.scope = [config.adults, config.max_stops]  # Preise gelten nur für dieselben Angaben
        self.entries: dict[tuple, dict] = {}
        oldest = ((now or datetime.now()) - timedelta(hours=CACHE_HOURS)).isoformat()
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    entry = json.loads(line)
                except ValueError:  # beim Abbruch halb geschriebene Zeile
                    continue
                if entry["zeit"] >= oldest and entry["umfang"] == self.scope:
                    self.entries[(entry["art"], *entry["termin"])] = entry
            path.write_text("".join(map(_line, self.entries.values())), encoding="utf-8")

    @staticmethod
    def _key(kind: str, query: Query) -> tuple:
        route = query.route
        return (kind, route.cabin, route.origin, "+".join(route.city), query.out.isoformat(), query.back.isoformat())

    def has(self, kind: str, query: Query) -> bool:
        return self._key(kind, query) in self.entries

    def add(self, kind: str, query: Query, **content) -> None:
        key = self._key(kind, query)
        entry = {"art": kind, "termin": key[1:], "umfang": self.scope, "zeit": datetime.now().isoformat(timespec="seconds")}
        self.entries[key] = {**entry, **content}
        with self.path.open("a", encoding="utf-8") as file:
            file.write(_line(self.entries[key]))

    def get(self, kind: str, query: Query) -> dict | None:
        return self.entries.get(self._key(kind, query))

    def fares(self, queries: Iterable[Query]) -> list[Fare]:
        return [Fare(query, *row) for query in queries for row in (self.get("seite", query) or {"fluege": ()})["fluege"]]


def _line(entry: dict) -> str:
    return json.dumps(entry, ensure_ascii=False) + "\n"


def missing(cache: Cache, kind: str, queries: list[Query], say: Callable[[str], None], label: str) -> Iterator[Query]:
    """Termine, die noch fehlen. Was im ersten Durchgang scheitert, kommt am Ende noch einmal dran."""
    for _ in range(2):
        pending = [query for query in queries if not cache.has(kind, query)]
        for number, query in enumerate(pending, 1):
            say(f"{label}: {number}/{len(pending)}")
            yield query


def load_pages(config: ScanConfig, source, fetcher: Fetcher, cache: Cache, queries: list[Query], label: str) -> None:
    """Lädt je Termin die Seite mit den Hinflügen."""
    for query in missing(cache, "seite", queries, fetcher.say, label):
        page = fetcher.get(lambda: source.page(config.request(query), (query.out, query.back)))
        if page is None:
            continue
        cache.add("seite", query, ueblich=page[1], fluege=[
            [float(item.price), j.duration, j.stops, j.origin, j.destination, " + ".join(j.airlines)]
            for item, j in page[0]
        ])


def load_details(config: ScanConfig, source, fetcher: Fetcher, cache: Cache, queries: list[Query]) -> None:
    """Kombiniert die zwei besten Hinflüge eines Termins mit ihren Rückflügen (3 Abrufe je Termin)."""
    for query in missing(cache, "details", queries, fetcher.say, "Details"):
        request, pair = config.request(query), (query.out, query.back)
        page = fetcher.get(lambda: source.page(request, pair))
        if page is None:
            continue
        value = request.value_per_hour
        best = sorted(page[0], key=lambda found: found[0].price + value * 2 * found[1].duration / 60)[:2]
        offers = []
        for outbound, _ in best:
            returns = fetcher.get(lambda: source.page(request, pair, outbound))
            offers += [source.offer(request, (outbound, item)) for item, _ in (returns or ([],))[0]]
        ranked = rank_offers(offers, request)
        if not ranked:
            continue
        chosen = {id(o): o for o in (ranked[:1] + sorted(ranked, key=lambda o: (o.price, o.duration))[:1])}
        cache.add("details", query, ueblich=page[1], verbindungen=[
            {
                "von": offer.outbound.origin,
                "nach": offer.outbound.destination,
                "preis": offer.price,
                "minuten": offer.duration,
                "bewertung": round(offer.score),
                "airlines": " + ".join(dict.fromkeys(name for j in offer.journeys for name in j.airlines)),
                "umstiege": max(j.stops for j in offer.journeys),
                "hinflug": journey_to_dict(offer.outbound),
                "rueckflug": journey_to_dict(offer.inbound),
                "link": offer.link,
            }
            for offer in chosen.values()
        ])


# --- Ergebnis ----------------------------------------------------------------

def summarize(config: ScanConfig, cache: Cache, pages: int) -> dict:
    """Verdichtet alle Preise auf das, was der Bericht braucht."""
    overview, weekly, fine = plan(config, cache)
    queries = list(dict.fromkeys(overview + weekly + fine))
    fares, wanted = cache.fares(queries), overview + weekly
    best = best_routes(cache.fares(overview))

    def cheapest(found: Iterable[Fare]) -> dict | None:
        fare = min(found, key=lambda f: (f.price, f.minutes), default=None)
        if fare is None:
            return None
        return {
            "preis": fare.price,
            "von": fare.origin,
            "nach": fare.destination,
            "hin": fare.query.out.isoformat(),
            "rueck": fare.query.back.isoformat(),
            "airlines": fare.airlines,
            "umstiege": fare.stops,
        }

    details = [
        {"klasse": query.route.cabin, "monat": f"{query.out:%Y-%m}", "hin": query.out.isoformat(),
         "rueck": query.back.isoformat(), "ueblich": entry["ueblich"], **offer}
        for query in queries
        if (entry := cache.get("details", query))
        for offer in entry["verbindungen"]
    ]
    return {
        "titel": config.title,
        "stand": datetime.now().isoformat(timespec="minutes"),
        "umfang": {
            "von": config.origins,
            "nach": ["+".join(city) for city in config.destinations],
            "vergleich": [out.isoformat() for out, _ in compared_dates(config)],
            "abflug": [config.depart_from.isoformat(), config.depart_to.isoformat()],
            "naechte": [config.min_nights, config.max_nights],
            "klassen": config.cabins,
            "personen": config.adults,
            "umstiege_max": config.max_stops,
        },
        "namen": config.names,
        "aufwand": {
            "abrufe": pages,
            "termine": sum(cache.has("seite", query) for query in queries),
            "geplant": [sum(cache.has("seite", query) for query in wanted), len(wanted)],
        },
        "wochen": [
            {"klasse": cabin, "woche": week.isoformat(), "alle": cheapest(found),
             "direkt": cheapest(f for f in found if not f.stops)}
            for (cabin, week), found in sorted(group(fares, "cabin", "week").items())
        ],
        "strecken": [  # die besten Strecken je Monat
            {"klasse": route.cabin, "strecke": [route.origin, "+".join(route.city)], "monat": month, **cheapest(found)}
            for (route, month), found in group(fares, "route", "month").items()
            if route in best
        ],
        "vergleich": [  # alle Strecken an denselben Terminen
            {"klasse": route.cabin, "strecke": [route.origin, "+".join(route.city)], **cheapest(found)}
            for (route,), found in group(cache.fares(overview), "route").items()
        ],
        "verbindungen": sorted(details, key=lambda d: (d["klasse"], d["monat"], d["bewertung"])),
    }


def text_summary(result: dict) -> str:
    """Kurzfassung fürs Terminal: je Klasse und Monat die Verbindung mit der besten Bewertung."""
    names = result["namen"]
    lines = [f"{result['titel']} (Stand {datetime.fromisoformat(result['stand']):%d.%m.%Y %H:%M})"]
    for cabin in result["umfang"]["klassen"]:
        lines.append(f"\n{CABINS[cabin]}: beste Mischung aus Preis und Reisezeit je Abflugmonat")
        months: dict[str, dict] = {}
        for entry in result["verbindungen"]:
            if entry["klasse"] == cabin:
                months.setdefault(entry["monat"], entry)  # nach Bewertung sortiert
        for month, best in months.items():
            stops = "direkt" if not best["umstiege"] else "mit Umstieg"
            lines.append(
                f"  {month[5:]}/{month[:4]}  {fmt_price(best['preis']):>8}  "
                f"{names.get(best['von'], best['von'])} – {names.get(best['nach'], best['nach'])}, "
                f"{best['airlines']}, {stops}, {fmt_day(date.fromisoformat(best['hin']))} bis "
                f"{fmt_day(date.fromisoformat(best['rueck']))}, {fmt_duration(best['minuten'])}"
            )
    return "\n".join(lines)


class Progress(StatusLine):
    """Statuszeile im Terminal; ohne Terminal (Automatik) höchstens eine Zeile je Minute."""

    def __init__(self, stream=None):
        super().__init__(stream)
        self.last = float("-inf")

    def __call__(self, message: str) -> None:
        if self.stream.isatty():
            super().__call__(message)
        elif time.monotonic() - self.last >= 60:
            self.last = time.monotonic()
            print(f"{datetime.now():%H:%M} {message}", file=self.stream, flush=True)


def main(argv: list[str] | None = None, make_source=None) -> int:
    parser = argparse.ArgumentParser(description="Preis-Scan über viele Monate, ohne KI.")
    parser.add_argument("--config", type=Path, default=HERE / "scan.json", help="Einstellungen (Standard: scan.json)")
    parser.add_argument("--ziel", type=Path, default=HERE / "ergebnis", help="Ordner für Bericht und Zwischenstand")
    parser.add_argument("--kopie", type=Path, metavar="DATEI", help="Bericht zusätzlich dort ablegen, z. B. in iCloud Drive")
    parser.add_argument("--plan", action="store_true", help="nur den Umfang anzeigen")
    parser.add_argument("--bericht", action="store_true", help="Bericht aus den geladenen Seiten neu schreiben")
    args = parser.parse_args(argv)
    say = Progress()
    fetcher = Fetcher(say)
    code = 0
    try:
        config = load_config(args.config, date.today())
        most = most_pages(config)
        # Eine Seite lädt etwa anderthalb Sekunden
        print(f"{config.title}: höchstens {most} Seitenabrufe, ungebremst etwa {most * (MIN_WAIT + 1.5) / 60:.0f} Minuten", flush=True)
        if args.plan:
            return 0
        args.ziel.mkdir(parents=True, exist_ok=True)
        cache = Cache(args.ziel / "seiten.jsonl", config)
        if not args.bericht:
            from sources import GoogleFlightsSource

            source = (make_source or GoogleFlightsSource)()
            source.check_airports([*config.origins, *chain(*config.destinations)])
            try:
                for stage, label in enumerate(("Überblick", "Wochen", "Feinsuche")):
                    load_pages(config, source, fetcher, cache, plan(config, cache)[stage], label)
                loaded = cache.fares(chain(*plan(config, cache)))
                load_details(config, source, fetcher, cache, detail_queries(loaded))
            except SearchError as error:  # Google sperrt: Bericht aus dem, was schon da ist
                say.clear()
                print(f"Fehler: {error}", file=sys.stderr)
                code = 1
        result = summarize(config, cache, fetcher.pages)
    except SearchError as error:
        say.clear()
        print(f"Fehler: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        say.clear()
        print("\nAbgebrochen – ein neuer Start macht dort weiter.", file=sys.stderr)
        return 130
    say.clear()
    if not result["wochen"]:
        print("Noch keine Preise geladen, daher kein Bericht.", file=sys.stderr)
        return 1
    (args.ziel / "ergebnis.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    write_html(result, args.ziel / "index.html")
    done, planned = result["aufwand"]["geplant"]
    print(text_summary(result))
    print(f"\n{fetcher.pages} Abrufe, {done} von {planned} geplanten Terminen geladen")
    print(f"Bericht: {args.ziel / 'index.html'}")
    if args.kopie:
        try:
            args.kopie.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(args.ziel / "index.html", args.kopie)
            print(f"Kopie:   {args.kopie}")
        except OSError as error:  # z. B. macOS ohne Freigabe für iCloud Drive
            print(f"Fehler: Kopie nach {args.kopie} nicht möglich ({error}).", file=sys.stderr)
            return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
