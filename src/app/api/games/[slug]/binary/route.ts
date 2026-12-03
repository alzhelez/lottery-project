import { NextResponse } from 'next/server'
import { startJob } from '@/lib/jobs'
import { runEngine } from '@/lib/python'
import { isValidSlug } from '@/lib/paths'

export const dynamic = 'force-dynamic'

export async function GET(req: Request, { params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params
  if (!isValidSlug(slug)) return NextResponse.json({ error: 'Неверный запрос' }, { status: 400 })
  const url = new URL(req.url)
  if (url.searchParams.get('diagnostics') === '1') {
    try {
      const event = await runEngine(['binary-diagnostics', '--game', slug], 120_000)
      return NextResponse.json({ diagnostics: event.binary_diagnostics ?? null })
    } catch (error) {
      return NextResponse.json({
        error: error instanceof Error ? error.message : 'Не удалось получить диагностику модели',
      }, { status: 409 })
    }
  }
  const raw = url.searchParams.get('draw_no')
  const drawNo = raw == null ? undefined : Number(raw)
  if (drawNo != null && (!Number.isInteger(drawNo) || drawNo < 1)) {
    return NextResponse.json({ error: 'Номер тиража должен быть положительным целым числом' }, { status: 400 })
  }
  try {
    const event = await runEngine([
      'binary-predict', '--game', slug,
      ...(drawNo == null ? [] : ['--draw-no', String(drawNo)]),
    ], 120_000)
    return NextResponse.json({ result: event.binary_prediction ?? null })
  } catch (error) {
    return NextResponse.json({
      error: error instanceof Error ? error.message : 'Не удалось построить бинарный прогноз',
    }, { status: 409 })
  }
}

export async function POST(req: Request, { params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params
  if (!isValidSlug(slug)) return NextResponse.json({ error: 'Неверный запрос' }, { status: 400 })
  let body: Record<string, unknown>
  try {
    body = await req.json()
  } catch {
    return NextResponse.json({ error: 'Ожидается JSON' }, { status: 400 })
  }
  const startNo = body.start_no == null ? undefined : Number(body.start_no)
  if (startNo != null && (!Number.isInteger(startNo) || startNo < 1)) {
    return NextResponse.json({ error: 'Начальный тираж должен быть положительным целым числом' }, { status: 400 })
  }
  return NextResponse.json({
    job: startJob('binary_train', slug, {
      ...(startNo == null ? {} : { start_no: startNo }),
      all_archive: body.all_archive === true,
      incremental: body.incremental === true,
    }),
  })
}
