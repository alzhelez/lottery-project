'use client'
import Link from 'next/link'
import { useCallback, useEffect, useState } from 'react'
import { AnalysisMethods, AnalysisOverview, type Analysis } from './AnalysisPanels'
import { ChaosPanel } from './ChaosPanel'
import { dateOnly, nf, plural, span } from './format'
import { GodModePanel } from './GodModePanel'
import { JournalPanel } from './JournalPanel'
import { OddsPanel } from './OddsPanel'
import { RulesPanel } from './RulesPanel'
import { StatsView } from './StatsView'
import { APP_VERSION } from '@/lib/version'
import { MyTickets } from './MyTickets'
import { CoverageCheck } from './CoverageCheck'
import { NextDrawCard } from './NextDrawCard'
import { DigitalTheoryCheck } from './DigitalTheoryCheck'
import { TicketsPanel } from './TicketsPanel'
import { useJob } from './useJob'
import { ResetPanel } from './ResetPanel'
import { RetrainedPanel, type RetrainedResult } from './RetrainedPanel'

export interface Info {
  slug: string
  title: string
  stolotoUrl: string
  draws: number
  first: { no: number; date: string } | null
  last: { no: number; date: string } | null
  nextNo: number | null
  missing: number
  activity: { active: boolean; daysSinceLast: number | null; checkedAt: string | null; dataAgeDays: number | null; threshold: number }
}

const TABS = [
  { id: 'overview', label: 'Обзор' },
  { id: 'methods', label: 'Сравнение методов' },
  { id: 'chaos', label: 'Порядок из хаоса' },
  { id: 'god', label: 'Переобучаемый режим' },
  { id: 'journal', label: 'Журнал прогнозов' },
  { id: 'stats', label: 'Статистика' },
  { id: 'odds', label: 'Шансы' },
  { id: 'tickets', label: 'Билеты' },
  { id: 'mine', label: 'Мои билеты' },
  { id: 'rules', label: 'Правила' },
  { id: 'retrained', label: 'Переобучённый' },
] as const

function countdown(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  const days = Math.floor(total / 86400)
  const hours = Math.floor((total % 86400) / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  const two = (v: number) => String(v).padStart(2, '0')
  return days ? `${days} д ${two(hours)}:${two(minutes)}:${two(seconds)}` : `${two(hours)}:${two(minutes)}:${two(seconds)}`
}

const EXPORTS = [
  { format: 'xlsx', what: 'all', label: 'Всё в Excel (.xlsx)' },
  { format: 'csv', what: 'draws', label: 'Тиражи (.csv)' },
  { format: 'csv', what: 'journal', label: 'Журнал прогнозов (.csv)' },
  { format: 'csv', what: 'methods', label: 'Сравнение методов (.csv)' },
  { format: 'csv', what: 'godmode', label: 'Лента переобучаемого режима (.csv)' },
]

export function GameView({ info }: { info: Info }) {
  const [tab, setTab] = useState<(typeof TABS)[number]['id']>('overview')
  const [analysis, setAnalysis] = useState<Analysis | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [retrained, setRetrained] = useState<RetrainedResult | null>(null)
  const [nextDrawDate, setNextDrawDate] = useState<string | null>(null)
  const [clock, setClock] = useState(() => Date.now())

  const loadAnalysis = useCallback(async () => {
    const r = await fetch(`/api/games/${info.slug}/results?kind=analysis`, { cache: 'no-store' })
    setAnalysis((await r.json()).result)
    setLoaded(true)
  }, [info.slug])
  useEffect(() => { loadAnalysis() }, [loadAnalysis])
  useEffect(() => {
    let alive = true
    const loadNextDate = async () => {
      try {
        const response = await fetch(`/api/games/${info.slug}/next`, { cache: 'no-store' })
        if (response.ok) { const data = await response.json(); if (alive) setNextDrawDate(data.date ?? null) }
      } catch { /* сервер перезапускается */ }
    }
    void loadNextDate()
    const refresh = window.setInterval(loadNextDate, 60_000)
    const tick = window.setInterval(() => setClock(Date.now()), 1000)
    return () => { alive = false; window.clearInterval(refresh); window.clearInterval(tick) }
  }, [info.slug])
  const job = useJob('analyze', info.slug, loadAnalysis)
  const loadRetrained = useCallback(async () => {
    try {
      const r = await fetch(`/api/games/${info.slug}/results?kind=retrained`, { cache: 'no-store' })
      if (r.ok) {
        const d = await r.json()
        setRetrained(d.result ?? null)
      }
    } catch { /* сервер перезапускается */ }
  }, [info.slug])
  const retrainJob = useJob('retrain', info.slug, () => {
    void loadRetrained().then(() => setTab('retrained'))
  })
  useEffect(() => { loadRetrained() }, [loadRetrained])

  const stale = analysis && info.last && analysis.last_draw_no !== info.last.no
  // анализ посчитан прошлой версией программы — в нём нет методов, добавленных после неё
  const oldVersion = analysis && analysis.version && analysis.version !== APP_VERSION ? analysis.version.split('_')[0] : null

  return (
    <main className="page">
      <nav className="crumbs"><Link href="/">Все игры</Link></nav>
      <section className="game-head">
        <div>
          <h1 data-testid="game-title">{info.title}</h1>
          <a href={info.stolotoUrl} target="_blank" rel="noreferrer" className="ext" data-testid="stoloto-link">
            Страница игры на stoloto.ru
          </a>
        </div>
        <div className="head-actions">
          {info.nextNo != null && (info.activity.active ? (
            <div className="next-draw" data-testid="next-draw">
              <span className="next-label">Прогноз на тираж</span>
              <div className="next-draw-row"><span className="next-no">№{info.nextNo}</span>{nextDrawDate && (() => { const drawAt = new Date(nextDrawDate).getTime(); const target = drawAt - 5 * 60_000; return drawAt > clock ? <div className="countdown head-countdown" data-testid="countdown" aria-live="off"><span className="countdown-label">до тиража (−5 мин)</span><span className="countdown-value">{countdown(target - clock)}</span></div> : null })()}</div>
            </div>
          ) : (
            <div className="next-draw inactive" data-testid="next-draw">
              <span className="next-label">Следующего тиража нет</span>
              <span className="next-no">Игра не проводится</span>
            </div>
          ))}
          {info.draws > 0 && (
            <details className="export-menu">
              <summary className="btn btn-ghost" data-testid="export-menu">Экспорт</summary>
              <div className="menu">
                {EXPORTS.map((e) => (
                  <a key={e.label} href={`/api/games/${info.slug}/export?format=${e.format}&what=${e.what}`} download
                    data-testid={`export-${e.format}-${e.what}`}>{e.label}</a>
                ))}
              </div>
            </details>
          )}
        </div>
      </section>

      {info.draws === 0 ? (
        <p className="empty">Тиражи этой игры ещё не загружены. Загрузите их <Link href="/">на главной странице</Link>.</p>
      ) : (
        <>
          <dl className="facts">
            <div>
              <dt>Тиражей в архиве</dt>
              <dd data-testid="draw-count">{nf.format(info.draws)}</dd>
              {info.missing > 0 && <dd className="sub">пропущено {nf.format(info.missing)} {plural(info.missing, 'номер', 'номера', 'номеров')}</dd>}
            </div>
            <div>
              <dt>Период игры</dt>
              <dd data-testid="period">{dateOnly(info.first?.date)} — {dateOnly(info.last?.date)}</dd>
              <dd className="sub">{info.first && info.last ? span(info.first.date, info.last.date) : ''}</dd>
            </div>
            <div>
              <dt>Последний тираж</dt>
              <dd>№{info.last?.no}</dd>
              <dd className="sub">{info.last?.date}</dd>
            </div>
          </dl>

          {!info.activity.active && (
            <p className="banner" data-testid="inactive-banner">
              Тиражей не было {Math.floor(info.activity.daysSinceLast ?? 0)} {plural(Math.floor(info.activity.daysSinceLast ?? 0), 'день', 'дня', 'дней')}{' '}
              (порог — {info.activity.threshold}): игра считается устаревшей. Анализ истории доступен, но прогнозы
              в журнал не записываются.
              {!info.activity.checkedAt && ' Архив этой игры ещё не проверялся загрузчиком — возможно, данные просто не обновлены.'}
            </p>
          )}
          {info.activity.active && (info.activity.dataAgeDays ?? 0) > 1 && (
            <p className="banner">
              Архив проверялся {Math.floor(info.activity.dataAgeDays ?? 0)} {plural(Math.floor(info.activity.dataAgeDays ?? 0), 'день', 'дня', 'дней')} назад.
              Загрузите новые тиражи перед прогнозом: прогноз, сделанный после тиража, журнал не засчитает.
            </p>
          )}
          <ResetPanel slug={info.slug} />
          <div className="tabs" role="tablist">
            {TABS.filter((t) => ['overview', 'methods', 'journal'].includes(t.id) || (t.id === 'retrained' && (retrained || retrainJob.running || retrainJob.job?.status === 'error'))).map((t) => (
              <button key={t.id} role="tab" aria-selected={tab === t.id} className={tab === t.id ? 'tab on' : 'tab'}
                onClick={(event) => { setTab(t.id); event.currentTarget.closest('details')?.removeAttribute('open') }} data-testid={`tab-${t.id}`}>{t.label}</button>
            ))}
            <details className="hidden-tabs">
              <summary className="tab" data-testid="tab-hidden">Скрытое</summary>
              <div className="hidden-tab-menu">
                {TABS.filter((t) => !['overview', 'methods', 'journal', 'retrained'].includes(t.id)).map((t) => (
                  <button key={t.id} role="tab" aria-selected={tab === t.id} className={tab === t.id ? 'tab on' : 'tab'}
                    onClick={(event) => { setTab(t.id); event.currentTarget.closest('details')?.removeAttribute('open') }} data-testid={`tab-${t.id}`}>{t.label}</button>
                ))}
              </div>
            </details>
          </div>

          {tab === 'overview' && (
            <div className="run-bar overview-actions" data-testid="full-retraining-control">
              <DigitalTheoryCheck slug={info.slug} />
              <button className="btn" onClick={() => { setRetrained(null); setTab('retrained'); void retrainJob.start() }} disabled={retrainJob.running || info.draws < 260} data-testid="run-full-retraining">{retrainJob.running ? 'Переобучение…' : 'Полное переобучение'}</button>
              <button className="btn" onClick={() => job.start()} disabled={job.running} data-testid="run-analysis">{job.running ? 'Идёт анализ…' : analysis ? 'Пересчитать анализ' : 'Запустить анализ'}</button>
              {retrainJob.running && <span className="muted small">{retrainJob.job?.progress?.model ?? retrainJob.job?.progress?.stage ?? 'Подготовка'}: {retrainJob.job?.progress?.done ?? 0} из {retrainJob.job?.progress?.total ?? '…'}</span>}
              {info.draws < 260 && <span className="muted small">Нужно не менее 260 тиражей.</span>}
              {retrainJob.error && <span className="error">{retrainJob.error}</span>}
              {retrainJob.job?.status === 'error' && <span className="error">{retrainJob.job.error}</span>}
              {job.running && <span className="muted small">{job.job?.progress?.model ? `Проверяю: ${job.job.progress.model} (${job.job.progress.done} из ${job.job.progress.total})` : 'Тесты случайности…'}</span>}
              {!job.running && analysis && <span className="muted small">Рассчитано {analysis.generated_at.replace('T', ' ')} по тиражам до №{analysis.last_draw_no}.</span>}
              {stale && !job.running && <span className="warn">Появились новые тиражи — пересчитайте анализ.</span>}
              {oldVersion && !job.running && <span className="warn" data-testid="analysis-old-version">Анализ посчитан прошлой версией программы ({oldVersion}) — нажмите «Пересчитать анализ».</span>}
              {job.job?.status === 'error' && <span className="error">Ошибка: {job.job.error}</span>}
              {job.error && <span className="error">{job.error}</span>}
            </div>
          )}
          {tab === 'overview' && <NextDrawCard slug={info.slug} stamp={analysis?.generated_at} onAnalyzed={loadAnalysis} />}
          {tab === 'overview' && <CoverageCheck slug={info.slug} />}


          {(tab === 'methods' || tab === 'chaos') && (
            <div className="run-bar">
              <button className="btn" onClick={() => job.start()} disabled={job.running} data-testid="run-analysis">{job.running ? 'Идёт анализ…' : analysis ? 'Пересчитать анализ' : 'Запустить анализ'}</button>
              {job.running && <span className="muted">Тесты случайности…</span>}
              {!job.running && analysis && <span className="muted">Рассчитано {analysis.generated_at.replace('T', ' ')} по тиражам до №{analysis.last_draw_no}.</span>}
              {job.job?.status === 'error' && <span className="error">Ошибка: {job.job.error}</span>}
              {job.error && <span className="error">{job.error}</span>}
            </div>
          )}

          {tab === 'overview' && (analysis ? <AnalysisOverview a={analysis} /> : loaded && <p className="empty">Запустите анализ — он займёт от секунд до пары минут.</p>)}
          {tab === 'methods' && (analysis ? <AnalysisMethods a={analysis} nextNo={info.nextNo} /> : loaded && <p className="empty">Запустите анализ, чтобы сравнить методы.</p>)}
          {tab === 'chaos' && <ChaosPanel slug={info.slug} chaos={analysis?.chaos} loaded={loaded} onDone={loadAnalysis} />}
          {tab === 'god' && <GodModePanel info={info} />}
          {tab === 'retrained' && retrained && <RetrainedPanel result={retrained} />}
          {tab === 'retrained' && !retrained && retrainJob.running && (
            <section className="panel" data-testid="retrained-panel">
              <h2>Переобучение выполняется</h2>
              <p className="muted">{retrainJob.job?.progress?.model ?? retrainJob.job?.progress?.stage ?? 'Подготовка'}:
                {' '}{retrainJob.job?.progress?.done ?? 0} из {retrainJob.job?.progress?.total ?? '…'}</p>
              <p>Первые 200 тиражей используются для обучения. Каждый следующий проверяется по всем методам.</p>
            </section>
          )}
          {tab === 'retrained' && !retrained && !retrainJob.running && (retrainJob.error || retrainJob.job?.status === 'error') && (
            <section className="panel error" data-testid="retrained-panel">{retrainJob.error ?? retrainJob.job?.error}</section>
          )}
          {tab === 'journal' && <JournalPanel info={info} />}
          {tab === 'stats' && <StatsView slug={info.slug} />}
          {tab === 'odds' && <OddsPanel slug={info.slug} />}
          {tab === 'tickets' && <TicketsPanel slug={info.slug} />}
          {tab === 'mine' && <MyTickets slug={info.slug} />}
          {tab === 'rules' && <RulesPanel slug={info.slug} stolotoUrl={info.stolotoUrl} lastNo={info.last?.no ?? null} />}
        </>
      )}
    </main>
  )
}
