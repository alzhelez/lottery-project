"""Уведомления в Telegram.

Настройка (.env в папке проекта):
    TELEGRAM_BOT_TOKEN=123456:ABC...   токен бота от @BotFather
    TELEGRAM_CHAT_ID=123456789         куда писать (узнать: lp.bat telegram setup)
    TELEGRAM_EVENTS=journal,auto,godmode,errors,drift,ev,tickets   какие события присылать (по умолчанию все)
    TELEGRAM_EV_THRESHOLD=1   порог ожидаемого возврата ближайшего тиража для события ev
    TELEGRAM_PROXY=socks5://host:port  если api.telegram.org недоступен напрямую (нужен pip install pysocks)
    TELEGRAM_API_BASE=https://...      свой адрес Bot API (зеркало или локальный сервер)

Отправка никогда не прерывает основную работу: ошибки пишутся в data/logs/telegram.log
(токен в журнале скрывается). Если api.telegram.org не отвечает, сообщение не теряется: оно
ложится в очередь data/telegram_outbox.json и уходит при следующей отправке (не старше суток),
а следующие 10 минут программа не тратит время на попытки связаться.
"""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta

import requests

from .games import data_dir
from .journal import LOWER

EVENTS = ("journal", "auto", "godmode", "errors", "drift", "ev", "tickets")
TIMEOUT = (10, 20)          # соединение, ответ
ATTEMPTS = 2
PAUSE_MIN = 10              # после неудачной попытки связи — столько минут не пытаемся снова
OUTBOX_MAX_AGE_H = 24
OUTBOX_MAX = 200
_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]+")
_lock = threading.RLock()
_down_until: datetime | None = None
_scrubbed = False


def config() -> dict:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    events = {e.strip() for e in os.environ.get("TELEGRAM_EVENTS", ",".join(EVENTS)).split(",") if e.strip()}
    return {
        "token": token,
        "chat_id": chat,
        "events": events,
        "base": os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/"),
        "proxy": os.environ.get("TELEGRAM_PROXY", "").strip() or None,
        "configured": bool(token and chat),
    }


def scrub(text: str) -> str:
    """Убирает токен бота из текста (адрес запроса попадает в текст ошибки requests)."""
    return _TOKEN_RE.sub("bot***", text)


def _log(text: str) -> None:
    global _scrubbed
    path = data_dir() / "logs" / "telegram.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        if not _scrubbed and path.exists():
            # журналы версий до 41.3.0 содержали токен в тексте ошибок — вычищаем один раз
            old = path.read_text(encoding="utf-8", errors="replace")
            clean = scrub(old)
            if clean != old:
                path.write_text(clean, encoding="utf-8")
        _scrubbed = True
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {scrub(text)}\n")


def _call(cfg: dict, method: str, **params) -> dict:
    proxies = {"https": cfg["proxy"], "http": cfg["proxy"]} if cfg["proxy"] else None
    last = None
    for attempt in range(ATTEMPTS):
        try:
            r = requests.post(f"{cfg['base']}/bot{cfg['token']}/{method}", json=params, timeout=TIMEOUT,
                              proxies=proxies)
            data = r.json()
            if data.get("ok"):
                return data
            last = data.get("description") or f"HTTP {r.status_code}"
            if r.status_code in (400, 401, 403, 404):
                raise Rejected(last)                    # неверный токен или чат — повтор не поможет
            if r.status_code == 429:
                time.sleep(min(int((data.get("parameters") or {}).get("retry_after", 2)), 30))
                continue
        except (requests.RequestException, ValueError) as exc:
            last = scrub(str(exc))
            if attempt + 1 < ATTEMPTS:
                time.sleep(1 + attempt)
            continue
        if attempt + 1 < ATTEMPTS:
            time.sleep(1 + attempt)
    raise RuntimeError(last or "нет ответа от Telegram")


class Rejected(RuntimeError):
    """Telegram отказал (неверный токен, чат, текст) — повтор не поможет."""


def _outbox_path():
    return data_dir() / "telegram_outbox.json"


def _load_outbox() -> list[dict]:
    try:
        return json.loads(_outbox_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save_outbox(items: list[dict]) -> None:
    from .fsutil import write_text
    path = _outbox_path()
    if not items:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, json.dumps(items[-OUTBOX_MAX:], ensure_ascii=False))


def _deliver(cfg: dict, item: dict) -> None:
    text = item["text"]
    if item.get("queued_at") and item.get("delayed"):
        text = f"<i>Отложено с {esc(item['queued_at'][11:16])} — Telegram был недоступен</i>\n" + text
    for part in _chunks(text):
        _call(cfg, "sendMessage", chat_id=cfg["chat_id"], text=part, parse_mode="HTML",
              disable_web_page_preview=True)


def outbox_info() -> dict:
    """Сколько сообщений ждёт отправки и с какого времени — для главной страницы."""
    items = _load_outbox()
    return {"queued": len(items), "queued_since": items[0]["queued_at"] if items else None}


def flush(cfg: dict | None = None) -> int:
    """Отправляет очередь неотправленных сообщений. Возвращает, сколько осталось."""
    global _down_until
    cfg = cfg or config()
    with _lock:
        items = _load_outbox()
        if not items or not cfg["configured"]:
            return len(items)
        if _down_until and datetime.now() < _down_until:
            return len(items)
        edge = (datetime.now() - timedelta(hours=OUTBOX_MAX_AGE_H)).isoformat(timespec="seconds")
        old = [i for i in items if i["queued_at"] < edge]
        if old:
            _log(f"очередь: {len(old)} сообщ. старше {OUTBOX_MAX_AGE_H} ч удалено")
        items = [i for i in items if i["queued_at"] >= edge]
        while items:
            try:
                _deliver(cfg, items[0])
            except Rejected as exc:
                _log(f"[{items[0]['event']}] не принято Telegram, удалено из очереди: {exc}")
            except RuntimeError as exc:
                _down_until = datetime.now() + timedelta(minutes=PAUSE_MIN)
                _log(f"[{items[0]['event']}] не отправлено (в очереди {len(items)}): {exc}")
                break
            items.pop(0)
        _save_outbox(items)
        return len(items)


def send(text: str, event: str = "auto", cfg: dict | None = None, force: bool = False) -> bool:
    """Отправляет сообщение (HTML). True — отправлено сейчас. False — не настроено, событие
    выключено или Telegram недоступен (тогда сообщение ждёт в очереди и уйдёт позже).
    force=True — отправить, даже если событие выключено в TELEGRAM_EVENTS (для теста; такое
    сообщение в очередь не ставится)."""
    global _down_until
    cfg = cfg or config()
    if not cfg["configured"] or (event not in cfg["events"] and not force):
        return False
    if not force:
        from .bot import muted          # кнопки бота «Сверка прогнозов / Автозапуск: выкл»
        if event in muted():
            return False
    item = {"text": text, "event": event, "queued_at": datetime.now().isoformat(timespec="seconds")}
    with _lock:
        if flush(cfg) == 0 and not (_down_until and datetime.now() < _down_until):
            try:
                _deliver(cfg, item)
                return True
            except Rejected as exc:
                _log(f"[{event}] не отправлено: {exc}")
                return False
            except RuntimeError as exc:
                _down_until = datetime.now() + timedelta(minutes=PAUSE_MIN)
                _log(f"[{event}] не отправлено, сообщение в очереди: {exc}")
        if force:
            return False
        _save_outbox(_load_outbox() + [{**item, "delayed": True}])
        return False


def _chunks(text: str, limit: int = 3900) -> list[str]:
    """Telegram принимает до 4096 символов — длинное сообщение делим по строкам."""
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit and cur:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur)
    return out


def updates(cfg: dict | None = None) -> list[dict]:
    """Чаты, которые писали боту: [{id, title}] — для настройки TELEGRAM_CHAT_ID."""
    cfg = cfg or config()
    data = _call(cfg, "getUpdates", timeout=0)
    chats = {}
    for u in data.get("result", []):
        msg = u.get("message") or u.get("channel_post") or u.get("my_chat_member") or {}
        chat = msg.get("chat") or {}
        if chat.get("id") is not None:
            title = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x) \
                or chat.get("username") or str(chat["id"])
            chats[chat["id"]] = {"id": chat["id"], "title": title, "type": chat.get("type")}
    return list(chats.values())


def me(cfg: dict | None = None) -> dict:
    cfg = cfg or config()
    return _call(cfg, "getMe")["result"]


# ── Тексты сообщений ──────────────────────────────────────────────────────

def esc(s) -> str:
    return html.escape(str(s))


def fmt_blocks(blocks) -> str:
    return " | ".join(" ".join(str(v) for v in b) for b in blocks)


def _rub(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ")


def _dec(v: float, digits: int) -> str:
    return f"{v:.{digits}f}".replace(".", ",")


SHORT = {"analysis_best": "Л", "analysis_consensus": "К", "chaos": "Х", "godmode": "Б",
         "golden": "З", "least": "Н", "final": "Ф",
         "final_v2": "Ф2", "consensus_v2": "К2", "godmode_v2": "Б2", "least_v2": "Н2"}


LEGEND = ("Ф — финальное предсказание (К и Б с весами по доверию, без Н), "
          "К — консенсус методов, Б — переобучаемый режим, "
          "Н — наименее вероятные (их лучше не брать); "
          "с цифрой 2 — вторая версия тех же методов: веса моделей по результату на последних тиражах")
ORDER = ("final", "analysis_consensus", "godmode", "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2")
# архивные методы (Л, З, Х) остаются в журнале и статистике, но в Telegram не показываются
TELEGRAM_HIDDEN = {"analysis_best", "golden", "chaos", "experiment"}


def journal_digest(games: list[tuple[str, list[dict]]]) -> str | None:
    """Одно сообщение о сверке прогнозов по всем играм загрузки: шапка с итогом и легендой,
    затем по каждой игре и тиражу — выпавшие числа и подпункт на каждый метод: сколько чисел
    угадано из скольких и выигрыш."""
    blocks, n, hits, expected, won = [], 0, 0, 0.0, 0.0
    for title, entries in games:
        checked = [e for e in entries if e.get("status") == "checked" and e.get("source") not in TELEGRAM_HIDDEN]
        if not checked:
            continue
        by_draw: dict[int, list[dict]] = {}
        for e in checked:
            by_draw.setdefault(e["draw_no"], []).append(e)
        if len(by_draw) > 1:
            # прогноз пишется на все тиражи до следующего цикла: по игре — одна сводка за все
            # сверенные тиражи, иначе сообщение растягивается на десятки экранов
            lines = [f"<b>{esc(title)}</b> №{min(by_draw)}–{max(by_draw)} ({_draws_word(len(by_draw))})"]
            for source in sorted({e["source"] for e in checked}, key=lambda s: ORDER.index(s) if s in ORDER else 9):
                es = [e for e in checked if e["source"] == source]
                h = sum(e["hits"] for e in es)
                total = sum(sum(len(b) for b in e["numbers"]) for e in es)
                label = SHORT.get(source, esc(es[0]["source_title"]))
                # у метода прогноз не на все тиражи сводки — иначе его «из N» не сравнить с остальными
                part = f" · по {len(es)} из {len(by_draw)} тир." if len(es) < len(by_draw) else ""
                if source in LOWER:
                    lines.append(f"  {label}: выпало {h} из {total} (меньше — лучше){part}")
                    continue
                w = sum(e.get("won") or 0 for e in es)
                lines.append(f"  {label}: {h} из {total} при ожидаемых {_dec(sum(e['expected'] for e in es), 1)}"
                             + (f" — выигрыш {_rub(w)} ₽" if w else "") + part)
                n += len(es)
                hits += h
                expected += sum(e["expected"] for e in es)
                won += w
            blocks.append("\n".join(lines))
            continue
        for no in sorted(by_draw):
            group = sorted(by_draw[no], key=lambda e: ORDER.index(e["source"]) if e["source"] in ORDER else 9)
            lines = [f"<b>{esc(title)}</b> №{no} (выпало <code>{esc(fmt_blocks(group[0]['actual']))}</code>)"]
            for e in group:
                total = sum(len(b) for b in e["numbers"])
                if e["source"] in LOWER:
                    # числа, которые не должны были выпасть: меньше — лучше, в итог не входят
                    lines.append(f"  {SHORT.get(e['source'], 'Н')}: выпало {e['hits']} из {total} (меньше — лучше)")
                    continue
                w = f" — выигрыш {_rub(e['won'])} ₽" if e.get("won") else ""
                lines.append(f"  {SHORT.get(e['source'], esc(e['source_title']))}: {e['hits']} из {total}{w}")
                n += 1
                hits += e["hits"]
                expected += e["expected"]
                won += e.get("won") or 0
            blocks.append("\n".join(lines))
    if not blocks:
        return None
    head = (f"<b>Сверка прогнозов</b>: {n} шт., угадано {hits} при ожидаемых {_dec(expected, 1)}"
            + (f"; выиграно {_rub(won)} ₽" if won else ""))
    return "\n\n".join([f"{head}\n{LEGEND}", *blocks])


def journal_message(title: str, entries: list[dict]) -> str | None:
    checked = [e for e in entries if e.get("status") in ("checked", "late")]
    if not checked:
        return None
    by_draw: dict[int, list[dict]] = {}
    for e in checked:
        by_draw.setdefault(e["draw_no"], []).append(e)
    lines = [f"<b>{esc(title)}</b> — сверка прогнозов"]
    for no in sorted(by_draw):
        group = by_draw[no]
        lines.append(f"\nТираж №{no}: выпало <code>{esc(fmt_blocks(group[0]['actual']))}</code>")
        for e in group:
            won = ", выигрыш " + f"{e['won']:,.0f}".replace(",", " ") + " ₽" if e.get("won") else ""
            late = " (прогноз после тиража — не засчитан)" if e["status"] == "late" else ""
            lines.append(f"• {esc(e['source_title'])}: угадано {e['hits']} при ожидаемых "
                         f"{e['expected']:.2f}".replace(".", ",") + won + late)
    return "\n".join(lines)


def auto_message(status: dict, predictions: dict[str, dict]) -> str:
    """Итог автозапуска: по каждой игре — активные методы Ф, К, Б, Н с числами на ближайший тираж."""
    games = status.get("games", {})
    added = sum(g.get("added", 0) or 0 for g in games.values())
    checked = sum(g.get("journal_checked", 0) or 0 for g in games.values())
    errors = [s for s, g in games.items() if g.get("fetch") == "error"]
    head = [f"<b>Автозапуск</b> {esc(status.get('started_at', '').replace('T', ' ')[:16])}",
            f"Новых тиражей: {added}, сверено прогнозов: {checked}"]
    if errors:
        head.append(f"Ошибки загрузки: {len(errors)} игр" if len(errors) > 5 else f"Ошибки загрузки: {esc(', '.join(errors))}")
    head.append(LEGEND)
    if not predictions:
        return "\n".join(head)
    head.append("Прогнозы на следующие тиражи:")
    parts = ["\n".join(head)]
    for p in predictions.values():
        lines = [f"<b>{esc(p['title'])}</b> №{p['next_no']}"]
        for label, nums in (("Ф", p.get("final")), ("К", p.get("consensus")),
                            (f"Б (на №{p['godmode_no']})" if p.get("godmode_no") else "Б", p.get("godmode")),
                            ("Н (не брать)", p.get("least")),
                            *((SHORT[s] + (" (не брать)" if s in LOWER else ""), (p.get("v2") or {}).get(s))
                              for s in ORDER if s.endswith("_v2"))):
            if nums:
                lines.append(f"  {label}: <code>{esc(fmt_blocks(nums))}</code>")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _draws_word(n: int) -> str:
    """«3 тиража», «5 тиражей», «21 тираж»."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} тираж"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} тиража"
    return f"{n} тиражей"


def _same_numbers(a, b) -> bool:
    """Л и К с одинаковыми числами (порядок не важен) — в сообщении одна строка «Л = К»."""
    if not a or not b or len(a) != len(b):
        return False
    return all(sorted(x) == sorted(y) for x, y in zip(a, b))


def godmode_message(title: str, res: dict) -> str:
    return (f"<b>{esc(title)}</b> — переобучаемый режим: {esc(res['stage'].lower())}\n"
            f"{esc(res['verdict'])}\n"
            f"Прогноз на тираж №{res['next']['no']}: <code>{esc(fmt_blocks(res['next']['numbers']))}</code>")


def godmode_all_message(state: dict) -> str:
    """Итог всеобъемлющего переобучаемого режима: по игре — среднее угаданное на проверочной половине
    против случайного выбора и p."""
    games = [state["games"][s] for s in state.get("order", [])]
    done = [g for g in games if g["status"] == "done"]
    lines = [f"<b>Всеобъемлющий переобучаемый режим</b> — готово: {len(done)} из {len(games)} игр, проверка с "
             f"{state.get('from', 1000)}-го тиража"]
    for g in games:
        if g["status"] == "done":
            sig = " ← заметно" if g.get("p_better", 1) < 0.05 else ""
            lines.append(f"• {esc(g['title'])}: {_dec(g['mean_hits'], 3)} при {_dec(g['baseline'], 3)} у случайного "
                         f"({'+' if g['excess_pct'] >= 0 else ''}{_dec(g['excess_pct'], 1)}%, p={_dec(g['p_better'], 3)}){sig}")
        elif g["status"] == "error":
            lines.append(f"• {esc(g['title'])}: ошибка — {esc(g.get('error', ''))}")
    lines.append("Числа — на проверочной половине тиражей, которую поиск не видел. p < 0,05 у одной игры из "
                 "многих бывает и случайно.")
    return "\n".join(lines)


def drift_message(title: str, alarms: list[dict]) -> str:
    lines = [f"<b>{esc(title)}</b> — возможный дрейф"]
    for a in alarms[:5]:
        lines.append(f"• {esc(a['title'])}, {esc(a['block'])}: {esc(a['check'])} — p={a['p_adjusted']:.4f}; "
                     f"{esc(a['detail'])}")
    lines.append("Это сигнал проверить, а не прогноз: тревога засчитывается, если повторится в следующих тиражах.")
    return "\n".join(lines)


def finding_message(found: dict) -> str:
    """Пара «игра + метод» впервые прошла заранее записанное правило находки (findings.py)."""
    rule = found["rule"]
    lines = ["<b>Подтверждённая находка</b> — метод прошёл заранее записанное правило"]
    for r in found["new"]:
        lines.append(f"• <b>{esc(r['title'])}</b> — {esc(r['source_title'])}: {r['n']} прогнозов журнала, "
                     f"{_dec(r['excess_pct'], 1)} % к случайному выбору, z = {_dec(r['z'], 2)}")
    lines.append(f"Правило: не меньше {rule['n_min']} прогнозов, записанных до тиража, и z ≥ {_dec(rule['z_crit'], 2)} "
                 f"(поправка на {rule['pairs']} пар «игра + метод»). Это повод проверить игру вручную, а не гарантия выигрыша: "
                 "отрыв в доли процента не покрывает долю организатора.")
    return "\n".join(lines)


def anomaly_message(changes: list[dict]) -> str:
    """Сторож аномалий: у каких игр проверка на случайность изменила вывод."""
    from .scan import LEVELS
    lines = ["<b>Сторож аномалий</b> — проверка тиражей на случайность изменила вывод"]
    for c in changes[:10]:
        q = f", q = {c['q_value']:.4f}".replace(".", ",") if c.get("q_value") is not None else ""
        lines.append(f"• <b>{esc(c['title'])}</b>: {esc(LEVELS[c['level']])} (было: {esc(LEVELS.get(c['before'], c['before']))}){q}")
        if c.get("tests") and c["level"] != "random":
            lines.append(f"  тесты: {esc(', '.join(c['tests'][:6]).lower())}")
    lines.append("Значимость — с поправкой на число игр. Отклонение — повод посмотреть игру, а не прогноз: "
                 "оно засчитывается, если держится в следующих тиражах.")
    return "\n".join(lines)


def ev_message(items: list[dict]) -> str:
    """Тиражи с высоким ожидаемым возвратом; у каждого — непопулярная комбинация (если игра
    позволяет её подобрать): при выигрыше суперприз реже придётся делить."""
    lines = ["<b>Ближайшие тиражи с высоким ожидаемым возвратом</b>"]
    for r in items:
        when = (r.get("date") or "").replace("T", " ")[:16]
        sp = f"{r['super_prize']:,.0f}".replace(",", " ")
        peak = (r.get("peak") or {})
        lines.append(f"• {esc(r['title'])} №{r['number']} ({esc(when)}): возврат {r['return']:.2f} "
                     f"на рубль, суперприз {sp} ₽".replace(".", ",", 1)
                     + (f" — максимум за {peak['days']} дн. наблюдений" if peak.get("is_max") else ""))
        if r.get("unpopular"):
            lines.append(f"  непопулярная комбинация: <code>{esc(fmt_blocks(r['unpopular']))}</code>")
    lines.append("Ожидание в среднем по очень большому числу билетов; почти все билеты проигрывают. "
                 "Непопулярная комбинация не повышает шанс — только снижает вероятность делить приз.")
    return "\n".join(lines)


def tickets_message(games: list[tuple[str, list[dict]]], total: dict | None = None) -> str | None:
    """Сверка купленных билетов: по игре — тираж, угадано, выигрыш; в конце — общий итог."""
    if not games:
        return None
    lines = ["<b>Мои билеты</b> — сверены с тиражами"]
    for title, tickets in games:
        lines.append(f"<b>{esc(title)}</b>")
        for t in tickets:
            hits = "+".join(str(h) for h in t["hits_by_block"])
            won = t.get("won")
            res = ("выплата пока неизвестна" if won is None else
                   f"выигрыш <b>{_rub(won)} ₽</b>" if won > 0 else "без выигрыша")
            lines.append(f"  №{t['draw_no']}: <code>{esc(fmt_blocks(t['numbers']))}</code> — угадано {hits}, {res}")
    if total and total.get("checked"):
        ret = f", возврат {_dec(total['return'], 2)} ₽ с рубля" if total.get("return") is not None else ""
        lines.append(f"Всего сверено {total['checked']}: потрачено {_rub(total['spent'])} ₽, "
                     f"выиграно {_rub(total['won'])} ₽{ret}")
    return "\n".join(lines)
