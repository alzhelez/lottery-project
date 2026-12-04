import { NextResponse } from 'next/server'
import { latestJob, startJob, type JobKind } from '@/lib/jobs'
import { isValidSlug } from '@/lib/paths'

export const dynamic = 'force-dynamic'

const KINDS: JobKind[] = [
  'fetch', 'scan', 'analyze', 'godmode', 'auto', 'rules',
  'chaos', 'godmode_all', 'retro', 'archive', 'reset', 'retrain', 'binary_train', 'numeric_train'
]
const NEEDS_GAME: JobKind[] = ['analyze', 'godmode', 'chaos', 'archive', 'reset', 'retrain', 'binary_train', 'numeric_train']

function parse(kind: unknown, game: unknown): { kind: JobKind; game: string | null } | string {
  if (!KINDS.includes(kind as JobKind)) return 'Неизвестный тип задачи'
  if (game != null && game !== '' && !isValidSlug(game)) return 'Недопустимое имя игры'
  const g = game ? String(game) : null
  if (NEEDS_GAME.includes(kind as JobKind) && !g) return 'Не указана игра'
  return { kind: kind as JobKind, game: g }
}

export async function GET(req: Request) {
  const sp = new URL(req.url).searchParams
  const p = parse(sp.get('kind'), sp.get('game'))
  if (typeof p === 'string') return NextResponse.json({ error: p }, { status: 400 })
  return NextResponse.json({ job: latestJob(p.kind, p.game) ?? null })
}

export async function POST(req: Request) {
  let body: Record<string, unknown>
  try {
    body = await req.json()
  } catch {
    return NextResponse.json({ error: 'Ожидается JSON' }, { status: 400 })
  }
  const p = parse(body.kind, body.game)
  if (typeof p === 'string') return NextResponse.json({ error: p }, { status: 400 })
  const params: Record<string, unknown> = {}
  if (p.kind === 'godmode') {
    // без бюджета — до исчерпания перебора, не дольше 8 часов
    const budget = Number(body.budget ?? 480)
    if (!Number.isFinite(budget) || budget < 1 || budget > 480) {
      return NextResponse.json({ error: 'Бюджет — от 1 до 480 минут' }, { status: 400 })
    }
    params.budget = budget
    params.resume = body.resume === true
  }
  if (p.kind === 'godmode_all') params.resume = body.resume === true
  if (p.kind === 'retro') {
    // «Провести анализ за …»: период в днях
    const days = Number(body.days ?? 7)
    if (![1, 3, 7, 14, 30].includes(days)) {
      return NextResponse.json({ error: 'Период анализа — 1, 3, 7, 14 или 30 дней' }, { status: 400 })
    }
    params.days = days
  }
  if (p.kind === 'binary_train') {
    const startNo = body.start_no == null ? undefined : Number(body.start_no)
    if (startNo != null && (!Number.isInteger(startNo) || startNo < 1)) {
      return NextResponse.json({ error: 'Начальный тираж должен быть положительным целым числом' }, { status: 400 })
    }
    params.start_no = startNo
    params.all_archive = body.all_archive === true
    params.incremental = body.incremental === true
  }
  if (p.kind === 'numeric_train') {
    params.min_train_draws = 30
    params.refit_every = 10
  }
  if (p.kind === 'reset') {
    if (body.clear === true) {
      params.clear = true
    } else if (body.use_last_change === true) {
      params.use_last_change = true
    } else {
      const date = String(body.date ?? '')
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) {
        return NextResponse.json(
            { error: 'Дата точки отсчёта должна быть в формате ГГГГ-ММ-ДД' },
            { status: 400 }
        )
      }
      params.date = date
    }
  }
  return NextResponse.json({ job: startJob(p.kind, p.game, params) })
}
