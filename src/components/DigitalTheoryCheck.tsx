'use client'

import { useRef, useState } from 'react'
import { BlockBalls } from './Balls'
import { useJob } from './useJob'

interface Forecast { source: string; numbers: number[][] }
interface NextPayload {
  sources?: Forecast[]
  archive?: Forecast[]
  v2?: Forecast[]
  least?: { numbers?: number[][] | null } | null
}
interface ParsedRow { short: string; title: string; source: string; masks: string[] }
interface ResultRow { short: string; title: string; source: string; slots: Array<Array<number | null>>; missing?: boolean }
interface TheoryResult { drawNo: number | null; rows: ResultRow[]; blocks: number[][]; repeated: number[][]; missing: string[] }
interface BinaryPrediction {
  draw_no: number
  rows: Record<string, { bits: string; base_predictions: Record<string, { bits: string }> }>
}
interface BinaryForecast { drawNo: number; label: string; blocks: number[][]; masks: string[]; usedRows: number }
interface NumericPrediction { draw_no: number; blocks: number[][]; formatted: string; installation: string; trained_through: number | null; hypothesis_predictions: Record<string, number[][]> }
interface NumericDiagnostics { trained_through: number | null; trained_from: number | null; replay_draws: number; installations: string[]; diagnostics: Record<string, Record<string, { walk_forward_brier: number | null; walk_forward_draws: number }>> }
interface BinaryDiagnosticBit {
  bit: number; trained: boolean; samples: number; holdout_samples: number
  holdout_brier: number | null; holdout_accuracy: number | null
  coefficient: number[] | null; intercept: number | null
}
interface BinaryDiagnosticGroup {
  samples: number; holdout_from: number | null; holdout_to: number | null
  meta_brier: number | null; meta_bits: BinaryDiagnosticBit[]
  base_models: Record<string, { samples: number; brier: number | null }>
}
interface BinaryDiagnostics {
  trained_through: number | null; holdout_fraction: number
  meta_brier: number | null; base_brier: Record<string, number | null>
  rows: Record<string, Record<string, BinaryDiagnosticGroup>>
}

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


const BINARY_ROWS = [
  { short: 'ФП', source: 'final' }, { short: 'ЛМА', source: 'analysis_best' },
  { short: 'КМ', source: 'analysis_consensus' }, { short: 'ПиХ', source: 'chaos' },
  { short: 'РБ', source: 'godmode' }, { short: 'ЗС', source: 'golden' },
  { short: 'НВ', source: 'least' }, { short: 'ФП2', source: 'final_v2' },
  { short: 'КМ2', source: 'consensus_v2' }, { short: 'РБ2', source: 'godmode_v2' },
  { short: 'НВ2', source: 'least_v2' },
]
const BINARY_METHODS = [
  { key: '5', label: 'Гипотеза №5' }, { key: '7', label: 'Гипотеза №7' },
  { key: '10', label: 'Гипотеза №10' }, { key: '12', label: 'Гипотеза №12' },
  { key: '14', label: 'Гипотеза №14' }, { key: 'meta', label: 'ИИ — метамодель' },
]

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
  const [startNo, setStartNo] = useState('14689')
  const [allArchive, setAllArchive] = useState(false)
  const [binaryForecasts, setBinaryForecasts] = useState<BinaryForecast[] | null>(null)
  const [binaryError, setBinaryError] = useState('')
  const [binaryBusy, setBinaryBusy] = useState(false)
  const [binaryDiagnostics, setBinaryDiagnostics] = useState<BinaryDiagnostics | null>(null)
  const [diagnosticsBusy, setDiagnosticsBusy] = useState(false)
  const [diagnosticsError, setDiagnosticsError] = useState('')
  const [numericPrediction, setNumericPrediction] = useState<NumericPrediction | null>(null)
  const [numericDiagnostics, setNumericDiagnostics] = useState<NumericDiagnostics | null>(null)
  const [numericError, setNumericError] = useState('')
  const [numericBusy, setNumericBusy] = useState(false)
  const [numericDiagnosticsBusy, setNumericDiagnosticsBusy] = useState(false)
  const [copiedKey, setCopiedKey] = useState('')
  const [copyError, setCopyError] = useState('')
  const numericJob = useJob('numeric_train', slug, (job) => {
    if (job.status === 'done') setNumericError('')
    else if (job.status === 'error') setNumericError(job.error ?? 'Обучение числового ИИ завершилось с ошибкой.')
  })
  const binaryJob = useJob('binary_train', slug, (job) => {
    if (job.status === 'done') setBinaryError('')
    else if (job.status === 'error') setBinaryError(job.error ?? 'Обучение ИИ завершилось с ошибкой.')
  })



  async function copyPrediction(value: string, key: string) {
    try {
      await navigator.clipboard.writeText(value)
      setCopiedKey(key)
      setCopyError('')
    } catch {
      setCopyError('Не удалось скопировать: разрешите доступ к буферу обмена в браузере.')
    }
  }

  const formatBlocks = (blocks: number[][]) => blocks.map((block) => block.join(',')).join('|') + '|'

  async function trainNumeric() {
    setNumericError('')
    setNumericPrediction(null)
    setNumericDiagnostics(null)
    try {
      await numericJob.start({})
    } catch (error) {
      setNumericError(error instanceof Error ? error.message : 'Ошибка запуска обучения числового ИИ.')
    }
  }

  async function loadNumericDiagnostics() {
    setNumericDiagnosticsBusy(true)
    setNumericError('')
    try {
      const response = await fetch('/api/games/' + slug + '/numeric-meta', { cache: 'no-store' })
      const payload = await response.json() as { diagnostics?: NumericDiagnostics; error?: string }
      if (!response.ok || !payload.diagnostics) throw new Error(payload.error ?? 'Числовая модель ещё не обучена.')
      setNumericDiagnostics(payload.diagnostics)
    } catch (error) {
      setNumericError(error instanceof Error ? error.message : 'Не удалось получить диагностику числовой модели.')
    } finally {
      setNumericDiagnosticsBusy(false)
    }
  }

  async function buildNumericForecast() {
    setNumericBusy(true)
    setNumericError('')
    setNumericPrediction(null)
    try {
      const nextResponse = await fetch('/api/games/' + slug + '/next', { cache: 'no-store' })
      if (!nextResponse.ok) throw new Error('Не удалось получить текущие числовые прогнозы методов.')
      const nextData = await nextResponse.json() as NextPayload & { draw_no?: number | null }
      if (!nextData.draw_no) throw new Error('Не удалось определить номер следующего тиража.')
      const rows: Record<string, number[][]> = {}
      for (const item of [...(nextData.sources ?? []), ...(nextData.archive ?? []), ...(nextData.v2 ?? [])]) {
        if (item?.source && Array.isArray(item.numbers)) rows[item.source] = item.numbers
      }
      if (nextData.least?.numbers) rows.least = nextData.least.numbers
      const response = await fetch('/api/games/' + slug + '/numeric-meta', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'predict', draw_no: nextData.draw_no, rows }),
      })
      const payload = await response.json() as { result?: NumericPrediction; error?: string }
      if (!response.ok || !payload.result) throw new Error(payload.error ?? 'Не удалось построить числовой прогноз.')
      setNumericPrediction(payload.result)
    } catch (error) {
      setNumericError(error instanceof Error ? error.message : 'Ошибка числового прогноза.')
    } finally {
      setNumericBusy(false)
    }
  }

  async function trainBinary() {
    setBinaryError('')
    setBinaryForecasts(null)
    setBinaryDiagnostics(null)
    const value = Number(startNo)
    if (!allArchive && (!Number.isInteger(value) || value < 1)) {
      setBinaryError('Укажите корректный номер начального тиража.')
      return
    }
    await binaryJob.start({ ...(allArchive ? {} : { start_no: value }), all_archive: allArchive })
  }

  async function updateBinary() {
    setBinaryError('')
    setBinaryForecasts(null)
    setBinaryDiagnostics(null)
    await binaryJob.start({ incremental: true })
  }

  async function loadBinaryDiagnostics() {
    setDiagnosticsBusy(true)
    setDiagnosticsError('')
    try {
      const response = await fetch('/api/games/' + slug + '/binary?diagnostics=1', { cache: 'no-store' })
      const payload = await response.json() as { diagnostics?: BinaryDiagnostics; error?: string }
      if (!response.ok || !payload.diagnostics) throw new Error(payload.error ?? 'Не удалось получить диагностику модели.')
      setBinaryDiagnostics(payload.diagnostics)
    } catch (error) {
      setDiagnosticsError(error instanceof Error ? error.message : 'Ошибка диагностики модели.')
    } finally {
      setDiagnosticsBusy(false)
    }
  }

  async function buildBinaryForecast() {
    setBinaryBusy(true)
    setBinaryError('')
    setBinaryForecasts(null)
    try {
      const nextResponse = await fetch('/api/games/' + slug + '/next', { cache: 'no-store' })
      if (!nextResponse.ok) throw new Error('Не удалось получить прогнозы методов на следующий тираж.')
      const nextData = await nextResponse.json() as NextPayload & { draw_no?: number | null }
      if (!nextData.draw_no) throw new Error('Не удалось определить номер следующего тиража.')
      const response = await fetch('/api/games/' + slug + '/binary?draw_no=' + nextData.draw_no, { cache: 'no-store' })
      const payload = await response.json() as { result?: BinaryPrediction; error?: string }
      if (!response.ok || !payload.result) throw new Error(payload.error ?? 'Не удалось построить прогноз ИИ.')
      const forecasts = new Map<string, number[][]>()
      for (const item of [...(nextData.sources ?? []), ...(nextData.archive ?? []), ...(nextData.v2 ?? [])]) {
        if (item?.source && Array.isArray(item.numbers)) forecasts.set(item.source, item.numbers)
      }
      if (nextData.least?.numbers) forecasts.set('least', nextData.least.numbers)
      const outputs = BINARY_METHODS.map((method) => {
        const blocks = [new Set<number>(), new Set<number>()]
        const masks: string[] = []
        let usedRows = 0
        for (const row of BINARY_ROWS) {
          const numbers = forecasts.get(row.source)
          const prediction = payload.result!.rows[row.short]
          const mask = method.key === 'meta' ? prediction?.bits : prediction?.base_predictions?.[method.key]?.bits
          if (!numbers || !mask || numbers.length !== 2 || numbers[0]?.length !== 4 ||
              numbers[1]?.length !== 4 || mask.length !== 8) {
            masks.push(row.short + ': нет данных')
            continue
          }
          usedRows++
          masks.push(row.short + ': ' + mask.slice(0, 4) + '/' + mask.slice(4))
          for (let block = 0; block < 2; block++) {
            const ordered = [...numbers[block]].sort((a, b) => a - b)
            for (let bit = 0; bit < 4; bit++) if (mask[block * 4 + bit] === '1') blocks[block].add(ordered[bit])
          }
        }
        return { drawNo: payload.result!.draw_no, label: method.label,
          blocks: blocks.map((block) => [...block].sort((a, b) => a - b)), masks, usedRows }
      })
      if (outputs.every((item) => item.usedRows === 0)) {
        throw new Error('Нет подходящих прогнозов формата 4/4. Для бинарного анализа нужны два блока по четыре числа у методов.')
      }
      setBinaryForecasts(outputs)
    } catch (error) {
      setBinaryError(error instanceof Error ? error.message : 'Не удалось построить бинарный прогноз.')
    } finally {
      setBinaryBusy(false)
    }
  }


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
          output.push({ short: row.short, title: row.title, source: row.source, slots: row.masks.map((mask) => mask.split('').map(() => null)), missing: true })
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
        output.push({ short: row.short, title: row.title, source: row.source, slots })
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
      <button className="btn" onClick={() => { setError(''); setResult(null); dialog.current?.showModal() }}
          data-testid="digital-theory-open">Проверка цифровой теории</button>
      <dialog ref={dialog} className="modal digital-theory-dialog" data-testid="digital-theory-dialog"
        onClick={(event) => { const rect = event.currentTarget.getBoundingClientRect();
          if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.current?.close() }}>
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
                  {!row.missing && <button type="button" className="btn btn-ghost digital-copy-button"
                    data-testid={`digital-copy-${METHODS[row.short]?.source ?? row.short}`}
                    onClick={() => void copyPrediction(row.slots.map((block) => block.filter((number): number is number => number !== null).join(',')).join('|') + '|', `row-${row.source}`)}>
                    {copiedKey === `row-${row.source}` ? 'Скопировано' : 'Копировать'}
                  </button>}
                </div>
              ))}
            </div>
            {result.missing.length > 0 && <p className="warn">Нет данных для методов: {result.missing.join(', ')}. Остальные строки обработаны.</p>}
            <h3>Объединённый результат</h3>
            <p className="muted small">Повторяющиеся числа показаны один раз и выделены обводкой.</p>
            <div className="digital-theory-total">
              <b>Объединённый прогноз после обработки:</b>
              <BlockBalls blocks={result.blocks} highlighted={result.repeated} tone="plain" size="md" />
              <button type="button" className="btn btn-ghost digital-copy-button" data-testid="digital-copy-combined"
                onClick={() => void copyPrediction(formatBlocks(result.blocks), 'combined')}>
                {copiedKey === 'combined' ? 'Скопировано' : 'Копировать'}
              </button>
            </div>
            {copyError && <p className="error" role="alert">{copyError}</p>}
          </section>
        )}
        <section className="binary-analysis" data-testid="binary-analysis">
          <h3>Бинарный анализ</h3>
          <p className="muted small">
            Пять гипотез строят отдельные прогнозы масок для 11 методов. ИИ обучается на исторических масках
            в режиме walk-forward: для каждого тиража используются только данные до него.
          </p>
          <div className="binary-training-controls">
            <label>
              Начальный тираж обучения
              <input className="input" type="number" min="1" value={startNo}
                disabled={allArchive || binaryJob.running}
                onChange={(event) => setStartNo(event.target.value)} />
            </label>
            <label className="binary-archive-option">
              <input type="checkbox" checked={allArchive} disabled={binaryJob.running}
                onChange={(event) => setAllArchive(event.target.checked)} />
              Весь доступный архив
            </label>
            <button className="btn" type="button" onClick={trainBinary} disabled={binaryJob.running}>
              {binaryJob.running ? 'Обучение ИИ…' : 'Обучить ИИ'}
            </button>
            <button className="btn" type="button" onClick={updateBinary} disabled={binaryJob.running}>
              {binaryJob.running ? 'Обновление ИИ…' : 'Дообучить ИИ'}
            </button>
            {binaryJob.running && <span className="muted small">
              {String(binaryJob.job?.progress?.stage ?? 'Подготовка')}: {String(binaryJob.job?.progress?.done ?? 0)}
              {' из '}{String(binaryJob.job?.progress?.total ?? '…')}
            </span>}
            {binaryJob.job?.status === 'done' && (() => {
              const summary = binaryJob.job.result?.binary_model as Record<string, unknown> | undefined
              return <span className="muted small">
                Модель обучена до тиража №{String(summary?.last_no ?? '')}. Восстановлено масок: {String(summary?.restored_cells ?? 0)};
                {' '}не удалось восстановить: {String(summary?.unresolved_cells ?? 0)}.
              </span>
            })()}
          </div>
          <p className="muted small">
            «Дообучить ИИ» использует сохранённую модель и добавляет только новые тиражи после контрольного номера.
            Если модель ещё не обучалась, сначала нажмите «Обучить ИИ».
          </p>
          <p className="muted small">
            По умолчанию обучение начинается с тиража №14689. До него установки отличались от текущих;
            режим «весь архив» включает старый период отдельно, не смешивая его с U1/U2.
          </p>
          <div className="modal-actions">
            <button className="btn" type="button" onClick={buildBinaryForecast} disabled={binaryBusy || binaryJob.running}>
              {binaryBusy ? 'Рассчитываю…' : 'Построить прогноз на следующий тираж'}
            </button>
            <button className="btn" type="button" onClick={loadBinaryDiagnostics} disabled={diagnosticsBusy || binaryJob.running}>
              {diagnosticsBusy ? 'Анализирую…' : 'Диагностика модели'}
            </button>
          </div>
          {(binaryError || binaryJob.error) && <p className="error" role="alert" data-testid="binary-analysis-error">{binaryError || binaryJob.error}</p>}
          {diagnosticsError && <p className="error" role="alert">{diagnosticsError}</p>}
          {binaryDiagnostics && (
            <div className="binary-forecast-results" data-testid="binary-analysis-diagnostics">
              <h3>Диагностика метамодели</h3>
              <p className="muted small">
                Обучение до тиража №{binaryDiagnostics.trained_through ?? '—'}.
                Контрольная выборка — последние {Math.round(binaryDiagnostics.holdout_fraction * 100)}% сохранённых примеров.
                Brier Score ниже — лучше; оценка ИИ рассчитана на отложенной части, не на обучающей.
              </p>
              <p>
                <strong>ИИ, общий Brier:</strong> {binaryDiagnostics.meta_brier == null ? 'недостаточно данных' : binaryDiagnostics.meta_brier.toFixed(4)}
              </p>
              <p className="muted small">
                Базовые гипотезы (walk-forward Brier): {Object.entries(binaryDiagnostics.base_brier).map(([key, value]) =>
                  '№' + key + ': ' + (value == null ? 'н/д' : value.toFixed(4))).join(' · ')}
              </p>
              {Object.entries(binaryDiagnostics.rows).map(([row, installations]) => (
                <details key={row}>
                  <summary>{row}</summary>
                  {Object.entries(installations).map(([installation, group]) => (
                    <div key={installation}>
                      <p className="muted small">
                        {installation}: примеров {group.samples}; контроль {group.holdout_from ?? '—'}–{group.holdout_to ?? '—'};
                        {' '}Brier ИИ {group.meta_brier == null ? 'н/д' : group.meta_brier.toFixed(4)}
                      </p>
                      <p className="muted small">
                        {group.meta_bits.map(bit =>
                          'b' + bit.bit + ' ' + (bit.holdout_brier == null ? 'н/д' : bit.holdout_brier.toFixed(3)) +
                          ' / acc ' + (bit.holdout_accuracy == null ? 'н/д' : (bit.holdout_accuracy * 100).toFixed(0) + '%') +
                          (bit.trained ? '' : ' (fallback)')).join(' · ')}
                      </p>
                      <details>
                        <summary className="muted small">Коэффициенты битов</summary>
                        {group.meta_bits.map(bit => (
                          <p className="muted small" key={bit.bit}>
                            Бит {bit.bit}: {bit.coefficient
                              ? 'intercept=' + (bit.intercept ?? 0).toFixed(3) + '; ' +
                                bit.coefficient.map((value, index) => 'x' + (index + 1) + '=' + value.toFixed(3)).join(', ')
                              : 'модель не обучена'}
                          </p>
                        ))}
                      </details>
                    </div>
                  ))}
                </details>
              ))}
            </div>
          )}
          {binaryForecasts && (
            <div className="binary-forecast-results" data-testid="binary-analysis-results">
              <h3>Прогнозы на тираж №{binaryForecasts[0]?.drawNo} по гипотезам и ИИ</h3>
              {binaryForecasts.map((forecast) => (
                <div className="binary-forecast-row" key={forecast.label}>
                  <b>{forecast.label}</b>
                  <BlockBalls blocks={forecast.blocks} tone="plain" size="md" />
                  <details>
                    <summary className="muted small">Маски по рядам ({forecast.usedRows} из 11)</summary>
                    <p className="muted small">{forecast.masks.join(' · ')}</p>
                  </details>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="binary-analysis" data-testid="numeric-meta-analysis">
          <h3>Числовая метамодель</h3>
          <p className="muted small">
            Отдельный числовой ИИ получает готовые числовые наборы пяти гипотез (№5, №7, №10, №12 и №14),
            обучается на историческом воспроизведении прогнозов и выбирает ровно четыре числа в каждом блоке.
            Блоки и установки U1/U2 обучаются независимо. Бинарная метамодель этим не изменяется.
          </p>
          <div className="binary-training-controls">
            <button className="btn" type="button" onClick={trainNumeric} disabled={numericJob.running}>
              {numericJob.running ? 'Обучение числового ИИ…' : 'Обучить числовой ИИ'}
            </button>
            {numericJob.running && (
              <button className="btn btn-ghost" type="button" onClick={() => void numericJob.cancel()}>
                Остановить обучение
              </button>
            )}
            <button className="btn btn-ghost" type="button" onClick={loadNumericDiagnostics}
              disabled={numericDiagnosticsBusy || numericJob.running}>
              {numericDiagnosticsBusy ? 'Загружаю…' : 'Диагностика числового ИИ'}
            </button>
            {numericJob.running && <span className="muted small">
              {String(numericJob.job?.progress?.stage ?? 'Подготовка') === 'numeric_replay'
                ? 'Исторический replay'
                : String(numericJob.job?.progress?.stage ?? '') === 'numeric_incremental_fit'
                  ? 'Дообучение коэффициентов'
                  : String(numericJob.job?.progress?.stage ?? '') === 'numeric_fit'
                    ? 'Обучение коэффициентов'
                    : String(numericJob.job?.progress?.stage ?? 'Подготовка')}
              : {String(numericJob.job?.progress?.done ?? 0)} из {String(numericJob.job?.progress?.total ?? '…')}
              {Number(numericJob.job?.progress?.total ?? 0) > 0 && (
                <> · {Math.round(100 * Number(numericJob.job?.progress?.done ?? 0) / Number(numericJob.job?.progress?.total ?? 1))}%</>
              )}
              {Number(numericJob.job?.progress?.first_draw ?? 0) > 0 && (
                <> · архив №{String(numericJob.job?.progress?.first_draw)}–{String(numericJob.job?.progress?.last_draw ?? '…')}</>
              )}
              {Number(numericJob.job?.progress?.done ?? 0) > 0 && Number(numericJob.job?.startedAt ?? 0) > 0 && (
                <> · осталось ~{Math.max(0, Math.ceil(
                  (Number(numericJob.job?.progress?.total ?? 0) - Number(numericJob.job?.progress?.done ?? 0)) /
                  (Number(numericJob.job?.progress?.done ?? 1) /
                    Math.max(0.01, (Date.now() - Number(numericJob.job?.startedAt ?? Date.now())) / 60000))
                ))} мин</>
              )}
            </span>}
            {numericJob.job?.status === 'done' && <span className="muted small">
              Обучение завершено до тиража №{String((numericJob.job.result?.numeric_model as Record<string, unknown> | undefined)?.last_no ?? '—')}.
            </span>}
          </div>
          <p className="muted small">
            Первое обучение строит историю целиком. Последующие запуски продолжают replay с контрольной точки
            и добавляют только новые тиражи; коэффициенты числовой модели обновляются инкрементально.
            Ежедневный запуск в 23:45 включается отдельным файлом numeric-schedule-install.bat.
            Бинарная метамодель не затрагивается.
          </p>
          <div className="modal-actions">
            <button className="btn" type="button" onClick={buildNumericForecast}
              disabled={numericBusy || numericJob.running}>
              {numericBusy ? 'Рассчитываю…' : 'Построить числовой прогноз'}
            </button>
          </div>
          {numericError && <p className="error" role="alert">{numericError}</p>}
          {numericDiagnostics && (
            <div className="binary-forecast-results">
              <h4>Walk-forward диагностика</h4>
              <p className="muted small">
                Исторических replay-тиражей: {numericDiagnostics.replay_draws}; обучение до №{numericDiagnostics.trained_through ?? '—'}.
                Установки: {numericDiagnostics.installations.join(', ')}.
              </p>
              {Object.entries(numericDiagnostics.diagnostics).map(([installation, blocks]) => (
                <div key={installation}>
                  <b>{installation}</b>
                  <p className="muted small">{Object.entries(blocks).map(([block, item]) =>
                    'Блок ' + (Number(block) + 1) + ': Brier ' +
                    (item.walk_forward_brier == null ? 'н/д' : item.walk_forward_brier.toFixed(4)) +
                    ', тиражей ' + item.walk_forward_draws).join(' · ')}</p>
                </div>
              ))}
            </div>
          )}
          {numericPrediction && (
            <div className="binary-forecast-results" data-testid="numeric-meta-results">
              <h4>Числовой прогноз на тираж №{numericPrediction.draw_no}</h4>
              <p className="muted small">Установка {numericPrediction.installation}; модель обучена до №{numericPrediction.trained_through ?? '—'}.</p>
              <div className="numeric-prediction-output">
                <BlockBalls blocks={numericPrediction.blocks} tone="plain" size="md" />
                <button type="button" className="btn btn-ghost digital-copy-button" data-testid="numeric-prediction-copy"
                  onClick={() => void copyPrediction(formatBlocks(numericPrediction.blocks), 'numeric')}>
                  {copiedKey === 'numeric' ? 'Скопировано' : 'Копировать'}
                </button>
              </div>
              {copyError && <p className="error" role="alert">{copyError}</p>}
              <details>
                <summary className="muted small">Числовые прогнозы пяти гипотез</summary>
                {Object.entries(numericPrediction.hypothesis_predictions).map(([key, blocks]) => (
                  <p className="muted small" key={key}>Гипотеза №{key}: {blocks[0].join(', ')} | {blocks[1].join(', ')}</p>
                ))}
              </details>
            </div>
          )}
        </section>
      </dialog>
    </>
  )
}
