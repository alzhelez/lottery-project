import { NextResponse } from 'next/server'
import { gameTitle } from '@/lib/games'
import { isValidSlug } from '@/lib/paths'
import { digitalExport } from '@/lib/predictions'

export const dynamic = 'force-dynamic'

const DAYS = [0, 1, 3, 7, 14, 30]      // 0 — все тиражи

/** Выгрузка прогнозов «в цифровом виде»: текстовый файл, строка на метод (ФП, ЛМА, КМ, …). */
export async function GET(req: Request, { params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params
  const searchParams = new URL(req.url).searchParams
  const drawsRaw = searchParams.get('draws')
  const draws = drawsRaw == null ? 0 : Number(drawsRaw)
  const days = Number(searchParams.get('days') ?? 7)
  if (!isValidSlug(slug) || (drawsRaw == null ? !DAYS.includes(days) : (!Number.isInteger(draws) || draws < 1 || draws > 100000))) {
    return NextResponse.json({ error: 'Укажите период или количество тиражей от 1 до 100000' }, { status: 400 })
  }
  const name = `prognozy_${slug}_${draws > 0 ? `${draws}draws` : days > 0 ? `${days}d` : 'all'}.txt`
  return new NextResponse(digitalExport(slug, gameTitle(slug), draws > 0 ? 0 : days, Date.now(), draws), {
    headers: { 'Content-Type': 'text/plain; charset=utf-8', 'Content-Disposition': `attachment; filename="${name}"` },
  })
}
