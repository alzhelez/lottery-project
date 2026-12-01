'use client'

import { useRef, useState } from 'react'
import { BlockBalls } from './Balls'

interface Forecast { source: string; numbers: number[][] }
interface NextPayload {
  sources?: Forecast[]
  archive?: Forecast[]
  v2?: Forecast[]
  least?: { numbers?: number[][] | null } | null
}
interface ParsedRow { short: string; title: string; source: string; masks: string[] }
interface ResultRow { short: string; title: string; slots: Array<Array<number | null>>; missing?: boolean }
interface TheoryResult { drawNo: number | null; rows: ResultRow[]; blocks: number[][]; repeated: number[][]; missing: string[] }

const METHODS: Record<string, { source: string; title: string }> = {
  'ФП': { source: 'final', title: 'Финальное предсказание' },
  'ЛМА': { source: 'analysis_best', title: 'Лучший метод анализа' },
  'КМ': { source: 'analysis_consensus', title: 'Консенсус методов' },
  'ПИХ': { source: 'chaos', title: 'Порядок из хаоса' },
  'РБ': { source: 'godmode', title: 'Переобучаемый режим' },
  'ЗС': { source: 'golden', title: 'Золотая середина' },
  'НВ': { source: 'least', title: 'Наименее вероятные' },
  'ФП2': { source: 'final_v2', title: 'Финальное предсказание v2' },
  'КМ2': { source: 'consensus_v2', title: 'Консенсус v2' },
  'РБ2': { source: 'godmode_v2', title: 'Переобучаемый режим v2' },
  'НВ2': { source: 'least_v2', title: 'Наименее вероятные v2' },
}

const EXAMPLE = 'ФП\t1010/0000\nЛМА\t1010/0001\nКМ\t0000/0010\nПиХ\t0100/0000\nРБ\t1010/0000\nЗС\t1100/0010\nНВ\t0010/1000\nФП2\t1000/0000\nКМ2\t1000/0000\nРБ2\t1000/0000\nНВ2\t0100/0000'

function parseRows(raw: string): ParsedRow[] {
  const rows: ParsedRow[] = []
  for (const line of raw.split(/\r?\n/)) {
    const value = line.trim().replace(/[\\]+$/, '').trim()
    if (!value || /^ряд\b/i.test(value)) continue
    const match = /^(\S+)\s+([01]{4})\/([01]{4})$/i.exec(value)
    if (!match) throw new Error('Не удалось разобрать строку «' + line + '». Ожидается: ФП<TAB>1010/0000')
    const short = match[1].toUpperCase()
    const method = METHODS[short]
    if (!method) throw new Error('Неизвестное сокращение «' + match[1] + '». Проверьте название метода.')
    rows.push({ short, title: method.title, source: method.source, masks: [match[2], match[3]] })
  }
  if (!rows.length) throw new Error('Добавьте хотя бы одну строку с сокращением и маской.')
  const seen = new Set<string>()
  for (const row of rows) {
    if (seen.has(row.source)) throw new Error('Метод «' + row.short + '» указан повторно.')
    seen.add(row.source)
  }
  return rows
}

export function DigitalTheoryCheck({ slug }: { slug: string }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [raw, setRaw] = useState('')
  const [result, setResult] = useState<TheoryResult | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function process() {
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const rows = parseRows(raw)
      const response = await fetch('/api/games/' + slug + '/next', { cache: 'no-store' })
      if (!response.ok) throw new Error('Не удалось получить прогнозы текущего тиража.')
      const data = await response.json() as NextPayload & { draw_no?: number | null }
      const forecasts = new Map<string, number[][]>()
      for (const item of [...(data.sources ?? []), ...(data.archive ?? []), ...(data.v2 ?? [])]) {
        if (item?.source && Array.isArray(item.numbers)) forecasts.set(item.source, item.numbers)
      }
      if (data.least?.numbers) forecasts.set('least', data.least.numbers)

      const countsByBlock: Array<Map<number, number>> = [new Map(), new Map()]
      const selectedByBlock: number[][] = [[], []]
      const output: ResultRow[] = []
      const missing: string[] = []
      for (const row of rows) {
        const numbers = forecasts.get(row.source)
        if (!numbers) {
          missing.push(row.short + ' — ' + row.title)
          output.push({ short: row.short, title: row.title, slots: row.masks.map((mask) => mask.split('').map(() => null)), missing: true })
          continue
        }
        if (numbers.length !== 2 || !Array.isArray(numbers[0]) || !Array.isArray(numbers[1]) || numbers[0].length !== row.masks[0].length || numbers[1].length !== row.masks[1].length) {
          throw new Error('Формат прогноза «' + row.short + '» не совпадает с маской 4/4. Проверка рассчитана на игру с двумя блоками по четыре числа.')
        }
        const slots = row.masks.map((mask, blockIndex) => mask.split('').map((bit, i) => {
          if (bit !== '1') return null
          const number = numbers[blockIndex][i]
          selectedByBlock[blockIndex].push(number)
          const counts = countsByBlock[blockIndex]
          counts.set(number, (counts.get(number) ?? 0) + 1)
          return number
        }))
        output.push({ short: row.short, title: row.title, slots })
      }
      const unique = selectedByBlock.map((block) => [...new Set(block)].sort((a, b) => a - b))
      const repeated = unique.map((block, index) => block.filter((number) => (countsByBlock[index].get(number) ?? 0) > 1))
      setResult({ drawNo: data.draw_no ?? null, rows: output, blocks: unique, repeated, missing })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось обработать цифровую теорию.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="run-bar">
        <button className="btn btn-ghost" onClick={() => { setError(''); setResult(null); dialog.current?.showModal() }}
          data-testid="digital-theory-open">Проверка цифровой теории</button>
      </div>
      <dialog ref={dialog} className="modal digital-theory-dialog" data-testid="digital-theory-dialog"
        onClick={(event) => { const rect = event.currentTarget.getBoundingClientRect();\n          if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.current?.close() }}>
        <div className="modal-head">
          <h2>Проверка цифровой теории</h2>
          <button className="icon-btn" type="button" aria-label="Закрыть окно"
            onClick={() => dialog.current?.close()}>×</button>
        </div>
        <p className="muted small">
          Вставьте строки в формате «сокращение — маска». Единица оставляет число на той же позиции прогноза,
          ноль исключает его. Поддерживаются два блока по четыре числа.
        </p>
        <textarea className="input digital-theory-input" value={raw} onChange={(e) => setRaw(e.target.value)}
          placeholder={EXAMPLE} rows={13} spellCheck={false} data-testid="digital-theory-input" />
        <div className="modal-actions">
          <button className="btn" type="button" onClick={process} disabled={busy} data-testid="digital-theory-process">
            {busy ? 'Обрабатываю…' : 'Обработать'}
          </button>
          <button className="btn btn-ghost" type="button" onClick={() => setRaw(EXAMPLE)}>Вставить пример</button>
        </div>
        {error && <p className="error" role="alert" data-testid="digital-theory-error">{error}</p>}
        {result && (
          <section className="digital-theory-results" data-testid="digital-theory-results">
            <h3>Результат для тиража {result.drawNo == null ? '' : '№' + result.drawNo}</h3>
            <div className="digital-theory-rows">
              {result.rows.map((row) => (
                <div className="digital-theory-row" key={row.short}>
                  <b>{row.short} — {row.title}</b>
                  <span className="muted">{row.missing ? 'Нет прогноза на текущий тираж' : 'Прогноз после обработки:'}</span>
                  <span className="digital-mask-output">
                    {row.slots.map((block, blockIndex) => (
                      <span className="digital-mask-block" key={blockIndex}>
                        {blockIndex > 0 && <span className="block-sep" aria-hidden>|</span>}
                        {block.map((number, index) => number == null
                          ? <span className="digital-mask-empty" key={index}>.</span>
                          : <span className="ball ball-plain" key={index}>{number}</span>)}
                      </span>
                    ))}
                  </span>
                </div>
              ))}
            </div>
            {result.missing.length > 0 && <p className="warn">Нет данных для методов: {result.missing.join(', ')}. Остальные строки обработаны.</p>}
            <h3>Объединённый результат</h3>
            <p className="muted small">Повторяющиеся числа показаны один раз и выделены обводкой.</p>
            <div className="digital-theory-total">
              <b>Прогноз после обработки:</b>
              <BlockBalls blocks={result.blocks} highlighted={result.repeated} tone="plain" size="md" />
            </div>
          </section>
        )}
      </dialog>
    </>
  )
}
