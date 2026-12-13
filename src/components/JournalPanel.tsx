'use client'
import { useCallback, useEffect, useState } from 'react'
import { BlockBalls } from './Balls'
import { nf, num, pct, plural, pval } from './format'
import type { Info } from './GameView'

interface Entry {
  id: string
  draw_no: number
  source: string
  source_title: string
  detail: string
  made_at: string
  status: 'pending' | 'checked' | 'late' | 'invalid'
  numbers: number[][]
  blocks: Array<{ name: string }>
  actual?: number[][]
  hits?: number
  expected?: number
  won?: number | null
  draw_date?: string
  mechanism?: 'L' | 'R' | null
  ordered?: boolean
  in_place?: number
  in_place_expected?: number
  retro?: boolean
}

interface Summary {
  source: string
  title: string
  checked: number
  pending: number
  late: number
  mean_hits?: number
  expected?: number
  excess_pct?: number
  p_better?: number | null
  won?: number
  money_checked?: number
  ordered_checked?: number
  in_place?: number
  in_place_expected?: number
  spent?: number
  return?: number
  p_sequential?: number | null
  goal?: 'fewer'
}

const SHORT: Record<string, string> = { analysis_best: 'Л', analysis_consensus: 'К', chaos: 'Х', godmode: 'Б', experiment: 'Э', golden: 'З', least: 'Н', final: 'Ф',
  final_v2: 'Ф2', consensus_v2: 'К2', godmode_v2: 'Б2', least_v2: 'Н2' }
const SOURCE_TITLE: Record<string, string> = {
  analysis_best: 'лучший метод', analysis_consensus: 'консенсус', chaos: 'порядок из хаоса', godmode: 'режим Бога',
  experiment: 'эксперимент «эхо ±3»', golden: 'золотая середина', final: 'финальное предсказание', least: 'наименее вероятные',
  final_v2: 'финальное предсказание v2', consensus_v2: 'консенсус v2', godmode_v2: 'режим Бога v2', least_v2: 'наименее вероятные v2',
}
const ORDER = ['final', 'chaos', 'analysis_best', 'analysis_consensus', 'godmode', 'experiment', 'golden', 'least',
  'final_v2', 'consensus_v2', 'godmode_v2', 'least_v2']

function drawTime(entry: Entry): string | null {
  const match = /(?:^|\\s)(\\d{2}:\\d{2})(?::\\d{2})?$/.exec(entry.draw_date ?? '')
  return match?.[1] ?? null
}

const STATUS: Record<Entry['status'], string> = {
  pending: 'ждёт тиража', checked: 'сверен', late: 'после тиража', invalid: 'не сверить',
}

export function JournalPanel({ info }: { info: Info }) {
  const [data, setData] = useState<{ entries: Entry[]; summary: Summary[]; counts?: { journal: number; retro: number }; byMechanism?: Array<{ mechanism: string; title: string; summary: Summary[] }> } | null>(null)
  const [source, setSource] = useState('all')
  const [selectedTimes, setSelectedTimes] = useState<string[]>([])
  const [selectedMechanisms, setSelectedMechanisms] = useState<Array<'L' | 'R'>>([])
  const [limit, setLimit] = useState(30)
  const [exportDays, setExportDays] = useState(7)
  const [exportDraws, setExportDraws] = useState(100)
  const lastNo = info.last?.no ?? 0
  const [expanded, setExpanded] = useState<Set<number>>(new Set())
  const toggle = (no: number) => setExpanded((prev) => {
    const next = new Set(prev)
    if (next.has(no)) next.delete(no)
    else next.add(no)
    return next
  })
  const load = useCallback(async () => {
    const r = await fetch(`/api/games/${info.slug}/journal`, { cache: 'no-store' })
    setData(await r.json())
  }, [info.slug])
  useEffect(() => { load() }, [load])

  if (!data) return null
  const sourceEntries = data.entries.filter((e) => source === 'all' || e.source === source)
  const timeOptions = [...new Set(sourceEntries.map(drawTime).filter((value): value is string => Boolean(value)))].sort()
  const mechanismOptions = (['L', 'R'] as const).filter((mechanism) => sourceEntries.some((entry) => entry.mechanism === mechanism))
  const timeAvailable = (time: string) => selectedMechanisms.length === 0 || sourceEntries.some((entry) =>
    drawTime(entry) === time && selectedMechanisms.includes(entry.mechanism as 'L' | 'R'))
  const mechanismAvailable = (mechanism: 'L' | 'R') => selectedTimes.length === 0 || sourceEntries.some((entry) =>
    selectedTimes.includes(drawTime(entry) ?? '') && entry.mechanism === mechanism)
  const toggleTime = (time: string) => setSelectedTimes((current) => {
    const next = current.includes(time) ? current.filter((value) => value !== time) : [...current, time]
    if (next.length && selectedMechanisms.length && !sourceEntries.some((entry) =>
      next.includes(drawTime(entry) ?? '') && selectedMechanisms.includes(entry.mechanism as 'L' | 'R'))) return current
    return next
  })
  const toggleMechanism = (mechanism: 'L' | 'R') => setSelectedMechanisms((current) => {
    const next = current.includes(mechanism) ? current.filter((value) => value !== mechanism) : [...current, mechanism]
    if (next.length && selectedTimes.length && !sourceEntries.some((entry) =>
      selectedTimes.includes(drawTime(entry) ?? '') && next.includes(entry.mechanism as 'L' | 'R'))) return current
    return next
  })
  const entries = sourceEntries.filter((entry) =>
    (!selectedTimes.length || selectedTimes.includes(drawTime(entry) ?? '')) &&
    (!selectedMechanisms.length || (entry.mechanism != null && selectedMechanisms.includes(entry.mechanism)))
  )
  // «Все»: одна строка на тираж, прогнозы источников раскрываются по нажатию
  const groups: Array<{ no: number; items: Entry[] }> = []
  const byNo = new Map<number, Entry[]>()
  for (const e of entries) {
    if (!byNo.has(e.draw_no)) {
      byNo.set(e.draw_no, [])
      groups.push({ no: e.draw_no, items: byNo.get(e.draw_no)! })
    }
    byNo.get(e.draw_no)!.push(e)
  }
  for (const g of groups) g.items.sort((a, b) => (ORDER.indexOf(a.source) + 9) % 9 - (ORDER.indexOf(b.source) + 9) % 9)

  // Совокупное покрытие: каждый фактический номер должен встретиться хотя бы
  // в одном проверенном прогнозе любого источника; повторы методов не учитываются.
  const allByNo = new Map<number, Entry[]>()
  for (const entry of data.entries) {
    if (!allByNo.has(entry.draw_no)) allByNo.set(entry.draw_no, [])
    allByNo.get(entry.draw_no)!.push(entry)
  }
  const collectivelyCovered = new Set<number>()
  const uncoveredByNo = new Map<number, number[][]>()
  for (const [drawNo, items] of allByNo) {
    const actual = items.find((entry) => entry.status === 'checked' && entry.actual)?.actual
    if (!actual?.length) continue
    const union = actual.map(() => new Set<number>())
    for (const entry of items) {
      if (entry.status !== 'checked') continue
      entry.numbers.forEach((block, index) => {
        if (union[index]) for (const number of block) union[index].add(number)
      })
    }
    const missed = actual.map((block, index) => block.filter((number) => !union[index]?.has(number)))
    uncoveredByNo.set(drawNo, missed)
    if (missed.every((block) => block.length === 0)) collectivelyCovered.add(drawNo)
  }
  const collectiveDrawCount = allByNo.size
  // фильтр — по всем источникам списка, включая те, что есть только в анализе за период
  const chips = ORDER.filter((s) => data.entries.some((e) => e.source === s))
    .map((s) => [s, data.entries.find((e) => e.source === s)!.source_title])

  return (
    <section className="panel" data-testid="journal">
      <p>
        Каждый прогноз на следующий тираж (анализ и режим Бога) записывается сюда до тиража, а после загрузки
        новых тиражей сверяется с результатом. Это проверка без подгонки: модель не видела тиража, на котором
        её оценивают. Прогнозы, сделанные по устаревшим данным уже после тиража, помечаются «после тиража»
        и в итог не входят.
      </p>

      <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap', margin: '8px 0' }}>
        <select className="input" value={exportDays} onChange={(e) => setExportDays(Number(e.target.value))}
          data-testid="digital-period" aria-label="Период выгрузки">
          <option value={1}>за сутки</option><option value={3}>за 3 дня</option><option value={7}>за неделю</option>
          <option value={14}>за 2 недели</option><option value={30}>за месяц</option><option value={0}>все тиражи</option>
        </select>
        <a className="btn" data-testid="digital-export" href={`/api/games/${info.slug}/digital?days=${exportDays}`} download>
          Выгрузить прогнозы в цифровом виде
        </a>
        <label className="budget digital-count-label">Количество тиражей <input type="number" min={1} max={100000} step={1} value={exportDraws} onChange={(e) => setExportDraws(Math.max(1, Math.min(100000, Number(e.target.value) || 1)))} data-testid="digital-draw-count" /></label>
        <a className="btn btn-ghost" data-testid="digital-export-count" href={`/api/games/${info.slug}/digital?draws=${exportDraws}`} download>
          Выгрузить за {exportDraws} {plural(exportDraws, 'тираж', 'тиража', 'тиражей')}
        </a>
        <span className="muted small">
          Текстовый файл: строка на метод (ФП, ЛМА, КМ, ПиХ, РБ, ЗС, НВ), тиражи от дальнего к ближайшему через «;»,
          на каждое число прогноза — 1 (выпало) или 0, поля через «/». Например, «ФП: 1000/0001».
        </span>
      </div>

      {data.entries.length === 0 ? (
        <p className="empty">Журнал пуст. Запустите анализ или режим Бога — прогноз на тираж №{info.nextNo} попадёт сюда.</p>
      ) : (
        <>
          <div className="table-wrap">
            <table className="data" data-testid="journal-summary">
              <thead>
                <tr>
                  <th>Источник</th><th className="r">Сверено</th><th className="r">Ждут</th>
                  <th className="r">Угадано в среднем</th><th className="r">Случайный выбор</th>
                  <th className="r">Разница</th><th className="r">p</th><th className="r" title="По реальным выплатам тиражей">Выиграно, ₽</th>
                  <th className="r" title="Числа прогноза на той же позиции, что в тираже (порядок выпадения)">На своём месте</th>
                </tr>
              </thead>
              <tbody>
                {data.summary.map((s) => (
                  <tr key={s.source}>
                    <td>{s.title}{s.goal === 'fewer' && <span className="sub">цель — выпасть реже случайного</span>}
                      {s.late > 0 && <span className="sub">не засчитано (после тиража): {s.late}</span>}</td>
                    <td className="r num">{s.checked}</td>
                    <td className="r num">{s.pending}</td>
                    <td className="r num">{num(s.mean_hits)}</td>
                    <td className="r num">{num(s.expected)}</td>
                    <td className="r num">{pct(s.excess_pct)}</td>
                    <td className="r num">{s.p_better == null && s.checked > 0 ? <span className="muted" title="p считается от 30 сверенных прогнозов">мало данных</span> : pval(s.p_better)}</td>
                    <td className="r num">{s.won != null ? `${nf.format(Math.round(s.won))} (${s.money_checked})` : '—'}
                      {s.return != null && <span className="sub">потрачено {nf.format(Math.round(s.spent ?? 0))}, возврат {num(s.return, 2)}</span>}</td>
                    <td className="r num">{s.in_place != null ? <>{s.in_place}<span className="sub">ожидалось {num(s.in_place_expected, 1)}</span></> : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted small">
            p — вероятность, что случайный выбор угадал бы столько же или больше (у «наименее вероятных» — столько же или меньше). Считается от 30 сверенных
            прогнозов: на меньшем числе разница почти всегда объясняется удачей. Доверие к методам по всем играм — на странице
            «Статистика». Числа прогноза записываются в
            предсказанном порядке выпадения; «на своём месте» — сколько из них вышли именно на той позиции.
          </p>
          {(data.byMechanism?.length ?? 0) > 0 && (
            <div className="table-wrap">
              <table className="data compact" data-testid="journal-by-mechanism">
                <thead><tr><th>Способ розыгрыша</th><th>Источник</th><th className="r">Сверено</th><th className="r">Угадано</th><th className="r">Случайный выбор</th><th className="r">Разница</th><th className="r">p</th></tr></thead>
                <tbody>
                  {data.byMechanism!.flatMap((m) => m.summary.filter((s) => s.checked > 0).map((s) => (
                    <tr key={m.mechanism + s.source}>
                      <td>{m.title}</td><td>{s.title}</td><td className="r num">{s.checked}</td>
                      <td className="r num">{num(s.mean_hits)}</td><td className="r num">{num(s.expected)}</td>
                      <td className="r num">{pct(s.excess_pct)}</td>
                      <td className="r num">{s.p_better == null ? <span className="muted">мало данных</span> : pval(s.p_better)}</td>
                    </tr>
                  )))}
                </tbody>
              </table>
            </div>
          )}

          {(data.counts?.retro ?? 0) > 0 && (
            <p className="note" data-testid="journal-retro-note">
              В списке ниже — все тиражи со всеми методами: {nf.format(data.counts!.journal)} прогнозов записаны в журнал до
              тиража, ещё {nf.format(data.counts!.retro)} <b>восстановлены анализом за период</b> — только по тиражам до
              каждого тиража, с пометкой в строке. Итоги по источникам выше считаются только по настоящему журналу;
              вместе они учтены в «Статистике».
            </p>
          )}
          <p className="note" data-testid="journal-collective-summary">
            Полностью угадано с учётом разных методов: <b>{collectivelyCovered.size} из {collectiveDrawCount}</b> тиражей.
            Повторяющиеся числа разных прогнозов учитываются один раз.
          </p>
          <div className="run-bar">
            {[['all', 'Все'], ...chips].map(([k, label]) => (
              <button key={k} className={`chip ${source === k ? 'on' : ''}`} onClick={() => setSource(k)}>{label}</button>
            ))}
          </div>

          <div className="journal-draw-filters" data-testid="journal-draw-filters">
            <div className="journal-filter-group" data-testid="journal-time-filter">
              <span className="muted small">Время тиража:</span>
              {timeOptions.map((time) => {
                const selected = selectedTimes.includes(time)
                return <button key={time} type="button" className={`chip ${selected ? 'on' : ''}`}
                  aria-pressed={selected} disabled={!selected && !timeAvailable(time)}
                  data-testid={`journal-time-${time.replace(':', '-')}`} onClick={() => toggleTime(time)}>{time}</button>
              })}
              {timeOptions.length === 0 && <span className="muted small">нет данных</span>}
            </div>
            <div className="journal-filter-group" data-testid="journal-mechanism-filter">
              <span className="muted small">Генератор чисел:</span>
              {mechanismOptions.map((mechanism) => {
                const selected = selectedMechanisms.includes(mechanism)
                return <button key={mechanism} type="button" className={`chip ${selected ? 'on' : ''}`}
                  aria-pressed={selected} disabled={!selected && !mechanismAvailable(mechanism)}
                  data-testid={`journal-mechanism-${mechanism}`} onClick={() => toggleMechanism(mechanism)}>
                  {mechanism === 'L' ? 'Лототрон' : 'ГСЧ'}
                </button>
              })}
              {mechanismOptions.length === 0 && <span className="muted small">нет данных</span>}
            </div>
            {(selectedTimes.length > 0 || selectedMechanisms.length > 0) && (
              <button type="button" className="link-btn" data-testid="journal-clear-draw-filters"
                onClick={() => { setSelectedTimes([]); setSelectedMechanisms([]) }}>Сбросить фильтры</button>
            )}
            {entries.length === 0 && <span className="muted small" data-testid="journal-filter-empty">По выбранной комбинации фильтров данных нет.</span>}
          </div>

          <div className="table-wrap">
            {source === 'all' ? (
              <table className="data" data-testid="journal-entries">
                <thead>
                  <tr><th>Тираж</th><th>Прогнозы</th><th className="journal-actual">Выпало</th><th className="r">Угадано по источникам</th><th className="r">Ожидалось</th><th className="r">Выигрыш, ₽</th></tr>
                </thead>
                <tbody>
                  {groups.slice(0, limit).flatMap((g) => {
                    const open = expanded.has(g.no)
                    const head = g.items[0]
                    const actual = g.items.find((e) => e.actual)?.actual
                    const won = g.items.reduce((acc, e) => (e.won != null && !e.source.startsWith('least') ? (acc ?? 0) + e.won : acc), null as number | null)
                    const status = g.items.some((e) => e.status === 'pending') ? 'pending'
                      : g.items.some((e) => e.status === 'checked') ? 'checked' : head.status
                    const rows = [
                      <tr key={`g${g.no}`} className={`group-row ${collectivelyCovered.has(g.no) ? 'collective-hit' : ''}`} data-testid="journal-draw" data-collective-hit={collectivelyCovered.has(g.no)} aria-expanded={open}
                        onClick={() => toggle(g.no)}>
                        <td>
                          <span className="caret">{open ? '▾' : '▸'}</span> №{g.no}
                          {head.mechanism && <span className="sub">{head.mechanism === 'L' ? 'лототрон' : 'ГСЧ'}</span>}
                          {head.draw_date && <span className="sub">тираж {head.draw_date}</span>}
                          <span className="sub">{STATUS[status]}</span>
                          {collectivelyCovered.has(g.no) && <span className="sub">полностью угадано совокупностью методов</span>}
                        </td>
                        <td>{g.items.length} {plural(g.items.length, 'источник', 'источника', 'источников')}
                          <span className="sub">{g.items.map((e) => e.source_title).join(', ')}</span></td>
                        <td className="journal-actual">{actual ? <BlockBalls blocks={actual} missed={uncoveredByNo.get(g.no)} tone="actual" size="sm" /> : <span className="muted">—</span>}</td>
                        <td className="r num">
                          {g.items.map((e) => (
                            <span key={e.id} className="hit-chip" title={e.source_title}>{SHORT[e.source] ?? e.source_title.slice(0, 1)} {e.hits ?? '—'}</span>
                          ))}
                        </td>
                        <td className="r num">{head.expected != null ? num(head.expected, 2) : '—'}</td>
                        <td className="r num">{won != null ? nf.format(won) : '—'}</td>
                      </tr>,
                    ]
                    if (open) {
                      for (const e of g.items) {
                        rows.push(
                          <tr key={e.id} className="sub-row" data-testid="journal-source-row">
                            <td><span className="sub">{e.retro ? 'анализ за период' : `прогноз ${e.made_at.replace('T', ' ').slice(0, 16)}`}</span>
                              <span className="sub">{STATUS[e.status]}</span>
                              {e.retro && <span className="sub" data-testid="journal-retro">восстановлен анализом за период</span>}
                              {e.status === 'pending' && lastNo >= e.draw_no && <span className="sub">тиража нет в архиве</span>}</td>
                            <td>{e.source_title}{e.detail && <span className="sub">{e.detail}</span>}</td>
                            <td className="journal-actual"><BlockBalls blocks={e.numbers} actual={e.actual} size="sm" />
                              {e.in_place != null && <span className="sub">на своём месте: {e.in_place}</span>}</td>
                            <td className="r num">{e.hits ?? '—'}</td>
                            <td className="r num">{e.expected != null ? num(e.expected, 2) : '—'}</td>
                            <td className="r num">{e.won != null ? nf.format(e.won) : '—'}</td>
                          </tr>,
                        )
                      }
                    }
                    return rows
                  })}
                </tbody>
              </table>
            ) : (
              <table className="data" data-testid="journal-entries">
                <thead>
                  <tr><th>Тираж</th><th>Источник</th><th>Прогноз</th><th className="journal-actual">Выпало</th><th className="r">Угадано</th><th className="r">Ожидалось</th><th className="r">Выигрыш, ₽</th></tr>
                </thead>
                <tbody>
                  {entries.slice(0, limit).map((e) => (
                    <tr key={e.id}>
                      <td>№{e.draw_no}{e.mechanism && <span className="sub">{e.mechanism === 'L' ? 'лототрон' : 'ГСЧ'}</span>}<span className="sub">{e.retro ? 'анализ за период' : `прогноз ${e.made_at.replace('T', ' ').slice(0, 16)}`}</span><span className="sub">{STATUS[e.status]}</span>
                        {e.status === 'pending' && lastNo >= e.draw_no && <span className="sub">тиража нет в архиве</span>}</td>
                      <td>{e.source_title}{e.detail && <span className="sub">{e.detail}</span>}</td>
                      <td><BlockBalls blocks={e.numbers} actual={e.actual} size="sm" /></td>
                      <td className="journal-actual">{e.actual ? <BlockBalls blocks={e.actual} missed={uncoveredByNo.get(e.draw_no)} tone="actual" size="sm" /> : <span className="muted">—</span>}</td>
                      <td className="r num">{e.hits ?? '—'}</td>
                      <td className="r num">{e.expected != null ? num(e.expected, 2) : '—'}</td>
                      <td className="r num">{e.won != null ? nf.format(e.won) : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          {(source === 'all' ? groups.length : entries.length) > limit && (
            <button className="link-btn" onClick={() => setLimit((v) => v + 100)} data-testid="journal-more">
              Показать ещё (всего {source === 'all' ? groups.length : entries.length})
            </button>
          )}
          {source === 'all' && groups.length > 0 && (
            <p className="muted small">Нажмите на тираж, чтобы увидеть прогноз каждого источника. Угадано: {Object.entries(SHORT).map(([k, v]) => `${v} — ${SOURCE_TITLE[k]}`).join(', ')}.</p>
          )}
        </>
      )}
    </section>
  )
}
