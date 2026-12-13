import { NextResponse } from 'next/server'
import { startJob } from '@/lib/jobs'
import { runEngine } from '@/lib/python'
import { isValidSlug } from '@/lib/paths'

export const dynamic = 'force-dynamic'
// Numeric replay can legitimately take several minutes on a large local archive.
// Keep the route execution limit aligned with the Python child-process timeout.
export const maxDuration = 600

const NUMERIC_PREDICTION_TIMEOUT_MS = 600_000

export async function GET(_req: Request, { params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params
  if (!isValidSlug(slug)) return NextResponse.json({ error: 'Неверный запрос' }, { status: 400 })
  try {
    const event = await runEngine(['numeric-diagnostics', '--game', slug], 60_000)
    return NextResponse.json({ diagnostics: event.numeric_diagnostics ?? null })
  } catch (error) {
    return NextResponse.json({
      error: error instanceof Error ? error.message : 'Не удалось получить диагностику числовой модели',
    }, { status: 409 })
  }
}

export async function POST(req: Request, { params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params
  if (!isValidSlug(slug)) return NextResponse.json({ error: 'Неверный запрос' }, { status: 400 })
  let body: Record<string, unknown>
  try { body = await req.json() } catch {
    return NextResponse.json({ error: 'Ожидается JSON' }, { status: 400 })
  }
  if (body.action === 'train') {
    return NextResponse.json({ job: startJob('numeric_train', slug, {
      min_train_draws: 30, refit_every: 50,
    }) })
  }
  if (body.action !== 'predict') {
    return NextResponse.json({ error: 'Неизвестное действие числовой метамодели' }, { status: 400 })
  }
  const drawNo = Number(body.draw_no)
  const rows = body.rows
  if (!Number.isInteger(drawNo) || drawNo < 1 || !rows || typeof rows !== 'object' || Array.isArray(rows)) {
    return NextResponse.json({ error: 'Некорректный номер тиража или числовые прогнозы методов' }, { status: 400 })
  }
  try {
    const event = await runEngine([
      'numeric-predict', '--game', slug, '--draw-no', String(drawNo),
      '--predictions-json', JSON.stringify({ rows }),
    ], NUMERIC_PREDICTION_TIMEOUT_MS)
    return NextResponse.json({ result: event.numeric_prediction ?? null })
  } catch (error) {
    return NextResponse.json({
      error: error instanceof Error ? error.message : 'Не удалось построить числовой прогноз',
    }, { status: 409 })
  }
}
