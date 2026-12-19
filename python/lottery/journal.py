"""Журнал прогнозов: прогноз записывается ДО тиража и сверяется, когда тираж загружен.

Это единственная проверка без какой-либо подгонки: модель ещё не видела тиража,
на котором её оценивают. Засчитываются только прогнозы, сделанные раньше времени
тиража (время берётся из архива); прогноз, сделанный по устаревшим данным уже после
тиража, помечается «после тиража» и в статистику не идёт.

Файл: data/journal/<игра>.json. Ретро-проверка (retro.py) — отдельно, data/journal_retro/<игра>.json:
это прогнозы, восстановленные задним числом по тиражам до каждого тиража, а не записанные заранее.
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime
from .clock import moscow

import numpy as np
from scipy import stats as sps

from .drawfile import BlockSpec, Draw, GameData, block_values, load_game_draws
from .fsutil import write_text
from .games import Game, data_dir
from .stats import hypergeom_moments

MIN_FOR_P = 30   # меньше сверенных прогнозов — p-value не показываем, это шум

SOURCES = {
    "analysis_best": "Лучший метод анализа",
    "analysis_consensus": "Консенсус методов",
    "godmode": "Переобучаемый режим",
    "chaos": "Порядок из хаоса",
    "least": "Наименее вероятные",
    "golden": "Золотая середина",
    "final": "Финальное предсказание",
    # версия 2 (42.13.0, lottery/v2.py): те же идеи с весами моделей по результату на последних тиражах;
    # считаются рядом с первой версией, сравнение — v2compare.py
    "consensus_v2": "Консенсус v2",
    "godmode_v2": "Переобучаемый режим v2",
    "least_v2": "Наименее вероятные v2",
    "final_v2": "Финальное предсказание v2",
}
# у этих источников цель — угадать МЕНЬШЕ случайного выбора (числа, которые не выпадут)
LOWER = {"least", "least_v2"}
# «финальные» голосования: итог → (голосующие…, штрафующий); у каждой версии — свои источники
FAMILIES = {"final": ("analysis_consensus", "godmode", "least"),
            "final_v2": ("consensus_v2", "godmode_v2", "least_v2")}
# пары «первая версия → вторая» для сравнения на одних и тех же тиражах
V2_PAIRS = (("final", "final_v2"), ("analysis_consensus", "consensus_v2"), ("godmode", "godmode_v2"), ("least", "least_v2"))
# «Архив» (42.11.0): методы не считаются в циклах автозапуска, не голосуют в «Финальном предсказании»
# и не показываются в Telegram. Запускаются вручную — «Запустить архивные методы» в автоанализе
# игры (lp.py archive): тогда их прогноз на ближайшие тиражи пишется в журнал и статистику.
ARCHIVED = {"analysis_best", "golden", "chaos"}
ACTIVE = tuple(s for s in SOURCES if s not in ARCHIVED)


def journal_path(slug: str, retro: bool = False):
    return data_dir() / ("journal_retro" if retro else "journal") / f"{slug}.json"


# ── хранение ────────────────────────────────────────────────────────────────
# Формат файла 2 (42.12.0): описание полей (blocks) хранится один раз в шапке, у записи — его номер;
# название источника в файл не пишется; запись — одна строка без отступов. Файл в 2,5 раза меньше,
# сведения те же. Записи старше SLIM_DAYS дней (уже сверенные) хранятся без служебных полей
# SLIM_DROP: числа, выпавшее, результат, выигрыш и время остаются — статистика не меняется.
# load() возвращает записи в прежнем виде (blocks — список, source_title — название), поэтому
# остальной код формата не замечает; старые файлы (формат 1) читаются как есть.
STORE_FORMAT = 2
SLIM_DAYS = 30
SLIM_DROP = ("detail", "based_on", "checked_at")


def _expand(journal: dict) -> dict:
    shared = journal.pop("blocks", None)
    journal.pop("format", None)
    for e in journal.get("entries", []):
        if shared is not None and isinstance(e.get("blocks"), int):
            e["blocks"] = shared[e["blocks"]]
        e.setdefault("source_title", SOURCES.get(e.get("source"), e.get("source")))
        e.setdefault("detail", "")
    return journal


def _old(e: dict, now: datetime) -> bool:
    if e.get("status") == "pending":
        return False
    try:
        return (now - datetime.fromisoformat(e["made_at"])).days > SLIM_DAYS
    except (KeyError, ValueError):
        return False


def _pack(journal: dict, now: datetime | None = None) -> str:
    now = now or moscow()
    shared: list = []
    index: dict[str, int] = {}
    lines = []
    for e in journal.get("entries", []):
        # название источника пишется, только если оно не из SOURCES (убранные методы: «эхо ±3» и т. п.)
        row = {k: v for k, v in e.items() if k != "source_title" or v != SOURCES.get(e.get("source"))}
        if isinstance(row.get("blocks"), list):
            key = json.dumps(row["blocks"], ensure_ascii=False, sort_keys=True)
            if key not in index:
                index[key] = len(shared)
                shared.append(row["blocks"])
            row["blocks"] = index[key]
        if _old(row, now):
            for k in SLIM_DROP:
                row.pop(k, None)
        elif not row.get("detail"):
            row.pop("detail", None)
        lines.append(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
    head = {k: v for k, v in journal.items() if k not in ("entries", "blocks", "format")}
    head.update({"format": STORE_FORMAT, "blocks": shared})
    return (json.dumps(head, ensure_ascii=False, separators=(",", ":"))[:-1]
            + ',"entries":[\n' + ",\n".join(lines) + "\n]}\n")


def load(slug: str, retro: bool = False) -> dict:
    try:
        return _expand(json.loads(journal_path(slug, retro).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {"game": slug, "entries": []}


def save(slug: str, journal: dict, retro: bool = False) -> None:
    write_text(journal_path(slug, retro), _pack(journal))


TARGET_MARGIN_S = 90      # прогноз должен быть записан хотя бы за полторы минуты до тиража
STALE_DAYS = 3            # архив старше — номер тиража по времени не угадать


def target_draw(data: GameData, now: datetime | None = None) -> dict:
    """Ближайший тираж, который точно ещё не прошёл к моменту записи прогноза.

    У быстрых игр (тираж каждые несколько минут) «последний загруженный + 1» обычно уже
    сыгран, пока идёт анализ всех игр, — такие прогнозы журнал не засчитывает. Поэтому:
      1. если API знает ближайший тираж (номер и время) и до него больше TARGET_MARGIN_S — он;
      2. иначе номер считается от последнего известного тиража (из API или архива): по
         расписанию игры, если оно есть в правилах («10:00, 11:07, …»), или с шагом —
         10-й процентиль интервалов между последними тиражами (чтобы скорее перескочить
         вперёд, чем опоздать; ночной перерыв даёт лишь более далёкий, но будущий тираж).
    Возвращает {no, date (ожидаемое время или None), how}."""
    import math
    from datetime import timedelta
    now = now or moscow()
    edge = now + timedelta(seconds=TARGET_MARGIN_S)
    last = data.draws[-1]
    anchor_no, anchor_dt = last.no, last.dt
    stale = {"no": last.no + 1, "date": None,
             "how": "архив давно не обновлялся — следующий за последним загруженным"}
    try:
        from .rules import load_rules
        rules_rec = load_rules(data.game.slug) or {}
    except Exception:  # noqa: BLE001 — правила необязательны
        rules_rec = {}
    nd = rules_rec.get("next_draw") or {}
    if nd.get("number") and nd.get("date") and int(nd["number"]) > last.no:
        try:
            dt = datetime.fromisoformat(str(nd["date"])[:19])
        except ValueError:
            dt = None
        if dt is not None:
            if dt >= edge:
                return {"no": int(nd["number"]), "date": dt, "how": "ближайший тираж по данным Столото"}
            anchor_no, anchor_dt = int(nd["number"]), dt
    if anchor_dt is None:
        return {"no": last.no + 1, "date": None, "how": "следующий за последним загруженным"}
    if anchor_dt < now - timedelta(days=STALE_DAYS):
        return stale
    sched = sorted(((rules_rec.get("schedule") or {}).get("times") or {}))
    if sched:
        no, dt = anchor_no, anchor_dt
        for _ in range(5000):
            hhmm = dt.strftime("%H:%M")
            nxt = next((t for t in sched if t > hhmm), None)
            day = dt if nxt else dt + timedelta(days=1)
            h, m = map(int, (nxt or sched[0]).split(":"))
            dt = day.replace(hour=h, minute=m, second=0, microsecond=0)
            no += 1
            if dt >= edge:
                return {"no": no, "date": dt, "how": "ближайший будущий тираж по расписанию"}
    times = [d.dt for d in data.draws[-61:]]
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:]) if a and b and b > a]
    if not gaps:
        return {"no": last.no + 1, "date": None, "how": "следующий за последним загруженным"}
    step = float(np.percentile(gaps, 10))
    k = max(1, math.ceil((edge - anchor_dt).total_seconds() / step))
    return {"no": anchor_no + k, "date": anchor_dt + timedelta(seconds=k * step),
            "how": "ближайший будущий тираж по интервалу между тиражами"}


def target_draws(data: GameData, now: datetime | None = None, horizon_s: float = 0.0, max_n: int = 1) -> list[dict]:
    """Ближайший будущий тираж (target_draw) и следующие за ним, чьё ожидаемое время — не
    позже now + horizon_s, всего не больше max_n. Автозапуск идёт раз в час, а быстрые игры
    разыгрываются каждые 5–15 минут: прогноз одного цикла записывается на все тиражи до
    следующего цикла — числа между циклами всё равно не меняются, а журнал набирает данные
    в разы быстрее. Следующий цикл заменяет ещё не сыгранные прогнозы свежими."""
    from datetime import timedelta
    now = now or moscow()
    first = target_draw(data, now)
    out = [first]
    if first["date"] is None:
        return out
    end = now + timedelta(seconds=horizon_s)
    cur = first
    while len(out) < max_n:
        # тираж сразу после cur: target_draw ищет первый, что позже now + TARGET_MARGIN_S
        nxt = target_draw(data, cur["date"] - timedelta(seconds=TARGET_MARGIN_S - 1))
        if nxt["date"] is None or nxt["no"] <= cur["no"] or nxt["date"] > end:
            break
        out.append(nxt)
        cur = nxt
    return out


def _entry(data: GameData, source: str, numbers, detail: str, now: datetime, draw_no: int,
           ordered: bool) -> dict:
    return {
        "id": uuid.uuid4().hex[:12],
        "draw_no": int(draw_no),
        "source": source,
        "source_title": SOURCES.get(source, source),
        "detail": detail,
        "made_at": now.isoformat(timespec="seconds"),
        "based_on": data.draws[-1].no,
        "blocks": [s.to_dict() for s in data.fmt.blocks],
        "numbers": [[int(v) for v in b] for b in numbers],
        "status": "pending",
        **({"ordered": True} if ordered else {}),
    }


def record_many(data: GameData, source: str, items: list[tuple[int, list[list[int]]]], detail: str | dict[int, str] = "",
                now: datetime | None = None, ordered: bool = False, mechanisms=None, force_shadow=()) -> list[dict]:
    """Прогнозы источника на несколько тиражей [(номер, числа)] — журнал читается и пишется один раз.
    Прогноз того же источника на тот же тираж заменяет прежний, пока тираж не сыгран."""
    now = now or moscow()
    journal = load(data.game.slug)
    nos = {int(no) for no, _ in items}
    entries = [e for e in journal["entries"]
               if not (e["draw_no"] in nos and e["source"] == source and e["status"] == "pending")]
    new = [_entry(data, source, numbers, detail[no] if isinstance(detail, dict) else detail,
                  now, no, ordered) for no, numbers in items]
    if data.game.slug == "4x20" and new and mechanisms:
        from .selection import Selection, segment
        policy = Selection.from_entries(entries, min(nos))
        for entry in new:
            no = entry["draw_no"]
            mech = mechanisms.get(no)
            entry["mechanism"] = mech
            if no in force_shadow or policy.excluded(segment(no, mech), source):
                entry["shadow"] = True
    journal["entries"] = entries + new
    save(data.game.slug, journal)
    return new


def record(data: GameData, source: str, numbers: list[list[int]], detail: str = "",
           now: datetime | None = None, draw_no: int | None = None, ordered: bool = False) -> dict:
    """Записывает прогноз на тираж draw_no (по умолчанию — ближайший будущий, target_draw)."""
    now = now or moscow()
    draw_no = draw_no or target_draw(data, now)["no"]
    return record_many(data, source, [(draw_no, numbers)], detail, now, ordered)[0]


# игры с фиксированными призами, у которых в ответе API о тираже нет выплат: призы — из
# официальной таблицы правил игры (rules.py, вкладка «Правила»), цена ставки — оттуда же.
# Кено 2.0: прогноз — 10 чисел, выигрыш — по строке «10 чисел в ставке, угадано k».
RULES_PRIZE_GAMES = {"keno2"}


def rules_prize_table(slug: str, counts: list[int]) -> dict | None:
    """Таблица призов из правил игры в формате архива выплат (None — игра не из списка или
    таблицы нет)."""
    if slug not in RULES_PRIZE_GAMES:
        return None
    from .rules import load_rules, official_prizes
    rules = load_rules(slug) or {}
    off = official_prizes(rules, len(counts), counts)
    if not off["prizes"]:
        return None
    return {"categories": {k: {"prize": v} for k, v in off["prizes"].items()},
            "price": (rules.get("next_draw") or {}).get("price"), "source": "rules"}


class PrizeLookup:
    """Таблица выплат тиража: из архива выплат (prizes.py), а если там тиража нет — из
    правил игры (RULES_PRIZE_GAMES)."""

    def __init__(self, slug: str, counts: list[int]):
        from . import prizes as prizes_mod
        self.archive = prizes_mod.keyed_history(slug, counts)
        self.rules = rules_prize_table(slug, counts)

    def get(self, draw_no: int) -> dict | None:
        return self.archive.get(draw_no) or self.rules

    def __contains__(self, draw_no: int) -> bool:
        return self.get(draw_no) is not None


def _payout(entry: dict, hits_by_block: list[int], prize_table: dict | None) -> float | None:
    """Выплата по реальной таблице призов тиража (None — таблицы нет или формат не тот)."""
    if not prize_table or any(b.get("mode", "set") != "set" for b in entry["blocks"]):
        return None
    key = "+".join(str(h) for h in hits_by_block)
    c = prize_table["categories"].get(key)
    return float(c["prize"]) if c and c.get("prize") else 0.0


def _price(prize_table: dict | None) -> float | None:
    """Цена билета (одной ставки) в этом тираже — чтобы сравнить выигрыш с затратами."""
    try:
        return float(prize_table["price"]) if prize_table and prize_table.get("price") else None
    except (TypeError, ValueError):
        return None


def _check(entry: dict, draw: Draw, now: datetime, prize_table: dict | None = None) -> dict:
    specs = [BlockSpec.from_dict(b) for b in entry["blocks"]]
    made = datetime.fromisoformat(entry["made_at"])
    draw_dt = draw.dt
    try:
        actual = [list(block_values(draw, s)) for s in specs]
    except (IndexError, TypeError):
        return {**entry, "status": "invalid", "checked_at": now.isoformat(timespec="seconds"),
                "note": "формат тиража не совпадает с форматом прогноза"}
    hits_by_block, expected, variance = [], 0.0, 0.0
    in_place, in_place_exp = 0, 0.0
    for s, pred, act in zip(specs, entry["numbers"], actual):
        hits_by_block.append(len(set(pred) & set(act)))
        m, v = hypergeom_moments(s.size, len(act), len(pred))
        expected += float(m)
        variance += float(v)
        if entry.get("ordered") and s.mode == "set":
            # «на своём месте»: число прогноза на той же позиции, что и в тираже
            in_place += sum(1 for a, b in zip(pred, act) if a == b)
            in_place_exp += min(len(pred), len(act)) / s.size
    # ретро-проверка (retro.py) считает прогноз задним числом по тиражам ДО этого — «после
    # тиража» к ней не относится, она хранится отдельно и помечена retro
    late = not entry.get("retro") and draw_dt is not None and made >= draw_dt
    return {
        **entry,
        "status": "late" if late else "checked",
        "checked_at": now.isoformat(timespec="seconds"),
        "draw_date": draw.date,
        "actual": actual,
        "hits_by_block": hits_by_block,
        "hits": int(sum(hits_by_block)),
        "expected": expected,
        "variance": variance,
        # «наименее вероятные» — не билет: выигрыш и цену не считаем
        "won": None if entry["source"] in LOWER else _payout(entry, hits_by_block, prize_table),
        "spent": None if entry["source"] in LOWER else _price(prize_table),
        **({"prize_source": "rules"} if prize_table and prize_table.get("source") == "rules"
           and entry["source"] not in LOWER else {}),
        **({"in_place": in_place, "in_place_expected": in_place_exp} if entry.get("ordered") else {}),
    }


def reconcile(game: Game, now: datetime | None = None, collect: list | None = None) -> int:
    """Сверяет ждущие прогнозы с загруженными тиражами. Возвращает число сверенных."""
    journal = load(game.slug)
    if not journal["entries"]:
        return 0
    now = now or moscow()
    by_no = {d.no: d for d in load_game_draws(game)}
    from . import prizes as prizes_mod
    tables: PrizeLookup | None = None
    changed = 0
    from .mechanics import mechanism_of_draw
    from .rules import load_rules
    rules = load_rules(game.slug)
    stored = None
    for i, e in enumerate(journal["entries"]):
        if e["status"] == "pending" and e["draw_no"] in by_no:
            if tables is None:
                tables = PrizeLookup(game.slug, [b["count"] for b in e["blocks"]])
                stored = prizes_mod.mechanisms(game.slug)
            d = by_no[e["draw_no"]]
            journal["entries"][i] = {**_check(e, d, now, tables.get(e["draw_no"])),
                                     "mechanism": mechanism_of_draw(game.slug, d.no, d.date, rules, stored)}
            if collect is not None:
                collect.append(journal["entries"][i])
            changed += 1
        elif e["source"] in LOWER:
            continue
        elif e["status"] in ("checked", "late") and e.get("won") is not None and "spent" not in e:
            # записи до 41.5.0: цены билета не было — дописываем из архива выплат
            if tables is None:
                tables = PrizeLookup(game.slug, [b["count"] for b in e["blocks"]])
            journal["entries"][i] = {**e, "spent": _price(tables.get(e["draw_no"]))}
            changed += 1
        elif e["status"] in ("checked", "late") and e.get("won") is None:
            # выплаты могли появиться в архиве позже самого тиража
            if tables is None:
                tables = PrizeLookup(game.slug, [b["count"] for b in e["blocks"]])
            table = tables.get(e["draw_no"])
            won = _payout(e, e["hits_by_block"], table) if table and e.get("hits_by_block") is not None else None
            if won is not None:
                # «Топ-3» и другие игры со ставками на цифры: _payout вернёт None — запись не меняется
                journal["entries"][i] = {**e, "won": won, "spent": _price(table)}
                changed += 1
    if changed:
        save(game.slug, journal)
    return changed


def summary(entries: list[dict]) -> list[dict]:
    """Итог по каждому источнику: сколько угадано против ожидания случайного выбора."""
    out = []
    for source, title in SOURCES.items():
        done = [e for e in entries if e["source"] == source and e["status"] == "checked"]
        pending = sum(1 for e in entries if e["source"] == source and e["status"] == "pending")
        late = sum(1 for e in entries if e["source"] == source and e["status"] == "late")
        if not done and not pending and not late:
            continue
        row = {"source": source, "title": title, "checked": len(done), "pending": pending, "late": late}
        if done:
            hits = np.array([e["hits"] for e in done], float)
            exp = np.array([e["expected"] for e in done], float)
            var = float(sum(e["variance"] for e in done))
            z = float((hits.sum() - exp.sum()) / math.sqrt(var)) if var > 0 else 0.0
            if source in LOWER:
                row["goal"] = "fewer"     # p_better — шанс случайно угадать столько же или МЕНЬШЕ
            row.update({
                "mean_hits": float(hits.mean()),
                "expected": float(exp.mean()),
                "excess_pct": float((hits.mean() - exp.mean()) / exp.mean() * 100) if exp.mean() else 0.0,
                "z": z,
                "p_better": (float(sps.norm.cdf(z) if source in LOWER else sps.norm.sf(z))
                             if len(done) >= MIN_FOR_P else None),
            })
            ordered = [e for e in done if "in_place" in e]
            if ordered:
                row.update({"ordered_checked": len(ordered), "in_place": int(sum(e["in_place"] for e in ordered)),
                            "in_place_expected": float(sum(e["in_place_expected"] for e in ordered))})
            paid = [e for e in done if e.get("won") is not None]
            if paid:
                row.update({"money_checked": len(paid), "won": float(sum(e["won"] for e in paid))})
                priced = [e for e in paid if e.get("spent")]
                if priced:
                    spent = float(sum(e["spent"] for e in priced))
                    row.update({"spent": spent, "won_priced": float(sum(e["won"] for e in priced)),
                                "return": float(sum(e["won"] for e in priced)) / spent if spent else None})
        out.append(row)
    return out


def view(slug: str) -> dict:
    journal = load(slug)
    entries = sorted(journal["entries"], key=lambda e: (e["draw_no"], e["made_at"]), reverse=True)
    by_mech = {}
    for m, title in (("L", "лототрон"), ("R", "ГСЧ")):
        part = [e for e in entries if e.get("mechanism") == m]
        if part:
            by_mech[m] = {"title": title, "summary": summary(part)}
    return {"game": slug, "entries": entries, "summary": summary(entries),
            "by_mechanism": by_mech if len(by_mech) > 1 else {}}


def sequential_p(entries: list[dict], lower: bool = False) -> float | None:
    """«Всегда верное» p (смесь Роббинса), как в приложении (src/lib/journalStats.ts): его
    можно смотреть после каждого тиража, ложной тревоги всё равно не чаще заявленного.
    lower=True — проверяется, что угадано МЕНЬШЕ случайного (наименее вероятные числа)."""
    done = [e for e in entries if e.get("status") == "checked"]
    if len(done) < MIN_FOR_P:
        return None
    s = float(sum(e["hits"] - e["expected"] for e in done)) * (-1.0 if lower else 1.0)
    v = float(sum(e["variance"] for e in done))
    if v <= 0 or s <= 0:
        return 1.0
    rho = 1.0 / (500 * v / len(done))
    log_lambda = -0.5 * math.log(1 + rho * v) + rho * s * s / (2 * (1 + rho * v))
    return float(min(1.0, math.exp(-log_lambda)))


def proven_source(slug: str) -> dict | None:
    """Источник, который по журналу этой игры устойчиво лучше случайного выбора
    (последовательное p < 0,05); None — такого нет."""
    entries = load(slug)["entries"]
    best = None
    for source, title in SOURCES.items():
        if source in LOWER:
            continue        # «наименее вероятные» — не числа для билета
        p = sequential_p([e for e in entries if e["source"] == source])
        if p is not None and p < 0.05 and (best is None or p < best["p"]):
            best = {"source": source, "title": title, "p": p}
    return best
