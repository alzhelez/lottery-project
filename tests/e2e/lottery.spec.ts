import { spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { expect, test, type APIRequestContext } from '@playwright/test'
import * as allure from 'allure-js-commons'

test.describe.configure({ mode: 'serial' })

test.beforeEach(async () => {
  await allure.epic('Интерфейс (сквозные тесты)')
  await allure.feature('Путь пользователя на моке API Столото')
})

const MOCK = 'http://127.0.0.1:3199'

async function runJob(request: APIRequestContext, data: Record<string, unknown>) {
  const { job } = await (await request.post('/api/jobs', { data })).json()
  for (let i = 0; i < 300; i++) {
    const { job: j } = await (await request.get(`/api/jobs/${job.id}`)).json()
    if (j.status !== 'running') return j
    await new Promise((r) => setTimeout(r, 500))
  }
  throw new Error('задача не завершилась')
}

test('загрузка всех игр через модальное окно и проверка на случайность', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('dialog')).toBeVisible()                 // данных нет — окно открывается само
  await page.getByTestId('start-fetch').click()
  await expect(page.getByTestId('fetch-4x20')).toContainText('Готово', { timeout: 180_000 })
  for (const slug of ['6x45plus', 'top-3', 'duel']) {
    await expect(page.getByTestId(`fetch-${slug}`)).toContainText('Готово')
  }
  // бинго (числа не выбираются) убраны из программы: не загружаются, хотя API их отдаёт
  for (const slug of ['ruslotto', 'bingo75']) await expect(page.getByTestId(`fetch-${slug}`)).toHaveCount(0)
  await expect(page.getByTestId('fetch-5x36')).toContainText('Нет архива')
  await expect(page.getByTestId('fetch-4x20')).toContainText('1 499')
  await expect(page.getByTestId('scan-status')).toContainText('завершена', { timeout: 120_000 })
  await page.getByRole('button', { name: 'Закрыть окно' }).click()

  const table = page.getByTestId('games-table')
  await expect(table.getByTestId('row-4x20')).toContainText('1 499')
  await expect(table.getByTestId('row-4x20')).toContainText('№13896')
  for (const slug of ['4x20', '6x45plus', 'top-3']) {
    await expect(table.getByTestId(`row-${slug}`)).not.toContainText('не проверялась')
  }
  await expect(table.getByTestId('row-ruslotto')).toHaveCount(0)
  await expect(table.getByTestId('row-duel')).toHaveCount(0)            // давно нет тиражей — не в основном списке
})

test('устаревшие игры вынесены в отдельный список', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId('toggle-obsolete')).toContainText('Устаревшие игры (1)')
  await page.getByTestId('toggle-obsolete').click()
  await expect(page.getByTestId('obsolete-table').getByTestId('row-duel')).toContainText(/день|дня|дней/)
  await page.getByRole('main').getByRole('link', { name: 'Дуэль' }).click()
  await expect(page.getByTestId('inactive-banner')).toBeVisible()
  await expect(page.getByTestId('next-draw')).toContainText('Игра не проводится')
})

test('страница игры: ссылка, количество тиражей, период, следующий тираж', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('main').getByRole('link', { name: '4 из 20' }).click()
  await expect(page).toHaveURL(/\/games\/4x20$/)
  await expect(page.getByTestId('game-title')).toHaveText('4 из 20')
  await expect(page.getByTestId('stoloto-link')).toHaveAttribute('href', 'https://www.stoloto.ru/4x20/game/')
  await expect(page.getByTestId('draw-count')).toHaveText('1 499')
  await expect(page.getByTestId('period')).toHaveText(/\d{2}\.\d{2}\.\d{4} — \d{2}\.\d{2}\.\d{4}/)
  await expect(page.getByTestId('next-draw')).toContainText('№13896')
  await expect(page.getByTestId('inactive-banner')).toHaveCount(0)
})

test('боковая панель: разделы, поиск игр, состояние и тема', async ({ page }) => {
  await page.goto('/odds')
  const side = page.getByTestId('sidebar')
  await expect(side.getByRole('link', { name: 'Статистика' })).toBeVisible()
  await expect(side.getByRole('link', { name: 'Итоги прогнозов' })).toHaveCount(0)   // раздел убран: его заменила «Статистика»
  await expect(side.getByRole('link', { name: 'Мои билеты' })).toBeVisible()
  await expect(page.getByTestId('side-4x20')).toBeVisible()
  await expect(page.getByTestId('side-status')).toContainText('Автозапуск')
  await page.getByTestId('side-search').fill('6 из')
  await expect(page.getByTestId('side-4x20')).toHaveCount(0)
  await page.getByTestId('side-6x45plus').click()
  await expect(page).toHaveURL(/\/games\/6x45plus$/)
  await expect(page.getByTestId('side-6x45plus')).toHaveAttribute('aria-current', 'page')
  await page.getByTestId('theme-toggle').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.getByTestId('theme-toggle').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
})

test('анализ: тесты случайности и сравнение методов', async ({ page }) => {
  test.setTimeout(300_000)
  // Для проверки таймера сохраняем весь ответ API (номер, активность, прогнозы и т. д.),
  // меняя только дату на будущую: иначе тест сам подменяет ответ неполным объектом.
  await page.route('**/api/games/4x20/next', async route => {
    const response = await route.fetch()
    const payload = await response.json() as Record<string, unknown>
    await route.fulfill({
      response,
      json: { ...payload, date: new Date(Date.now() + 60 * 60_000).toISOString() },
    })
  })
  await page.goto('/games/4x20')
  await page.getByTestId('run-analysis').click()
  await expect(page.getByTestId('overview')).toBeVisible({ timeout: 120_000 })
  await expect(page.getByTestId('overview')).toContainText('Равномерность частот')
  // на «Обзоре» — ближайший тираж: таймер, прогнозы источников из журнала, наименее вероятные числа
  const next = page.getByTestId('next-card')
  await expect(next).toContainText('Ближайший тираж №13896')
  await expect(page.getByTestId('countdown')).toContainText(':')
  await expect(next.getByTestId('countdown')).toHaveCount(0)
  // активные методы: Ф, К (Б появится после режима Бога); архивные Л, З, Х в карточке не показываются
  await expect(page.getByTestId('next-analysis_consensus')).toContainText('Консенсус методов')
  await expect(page.getByTestId('next-final')).toContainText('Финальное предсказание')
  // цифровая маска выбирает числа строго по позициям прогноза; выгрузка поддерживает и последние N тиражей
  await page.getByTestId('digital-theory-open').click()
  await page.getByRole('button', { name: 'Вставить пример' }).click()
  await expect(page.getByTestId('digital-theory-input')).toHaveValue(/^ФП/)
  await expect(page.getByTestId('digital-theory-input')).not.toHaveValue(/Ряд\s+Прогноз/)
  await page.getByTestId('digital-theory-input').fill('ФП\t1000/1000\nКМ\t1000/1000')
  await page.getByTestId('digital-theory-process').click()
  const theory = page.getByTestId('digital-theory-results')
  await expect(theory).toContainText('Финальное предсказание')
  const theoryNextResponse = await page.request.get('/api/games/4x20/next')
  expect(theoryNextResponse.ok()).toBeTruthy()
  const theoryNext = await theoryNextResponse.json() as { sources: Array<{ source: string; numbers: number[][] }> }
  const pickedByBlock = [0, 1].map((block) => ['final', 'analysis_consensus'].map((source) => {
    const forecast = theoryNext.sources.find((item) => item.source === source)
    expect(forecast?.numbers?.[block]?.[0]).toBeDefined()
    return forecast!.numbers[block][0]
  }))
  const uniqueByBlock = pickedByBlock.map((picked) => [...new Set(picked)])
  const repeatedByBlock = uniqueByBlock.map((unique, block) => unique.filter((number) => pickedByBlock[block].filter((value) => value === number).length > 1))
  await expect(theory.locator('.digital-theory-total .ball')).toHaveCount(uniqueByBlock.reduce((sum, values) => sum + values.length, 0))
  await expect(theory.locator('.digital-mask-empty')).toHaveCount(12)
  await expect(theory.locator('.digital-theory-total [data-repeat]')).toHaveCount(repeatedByBlock.reduce((sum, values) => sum + values.length, 0))
  await expect(theory.getByTestId('digital-copy-final')).toBeVisible()
  await expect(theory.getByTestId('digital-copy-combined')).toBeVisible()
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await theory.getByTestId('digital-copy-final').click()
  const copied = await page.evaluate(() => navigator.clipboard.readText())
  expect(copied).toBe(`${pickedByBlock[0][0]}|${pickedByBlock[1][0]}|`)
  const digitalExport = await page.request.get('/api/games/4x20/digital?draws=1')
  expect(digitalExport.ok()).toBeTruthy()
  expect(await digitalExport.text()).toContain('за последний тираж')
  await page.mouse.click(1, 1)
  await expect(page.getByTestId('digital-theory-dialog')).not.toBeVisible()
  for (const id of ['next-analysis_best', 'next-golden', 'next-chaos', 'next-archive']) await expect(page.getByTestId(id)).toHaveCount(0)
  // пока метод один, общих чисел не выделяем: «Ф» повторяет «К»
  await expect(page.getByTestId('next-common')).toHaveCount(0)
  await expect(next.locator('[data-common]')).toHaveCount(0)
  // пометка популярности у прогноза и «редкая комбинация» без признаков популярного выбора
  await expect(page.getByTestId('next-analysis_consensus').locator('xpath=ancestor-or-self::div[@class="next-source"][1]').locator('[data-testid^="rarity-"]')).toHaveCount(1)
  await expect(page.getByTestId('next-rare')).toContainText('не прогноз')
  await expect(page.getByTestId('next-rare').locator('.ball')).toHaveCount(8)
  // деньги: ожидаемый возврат ближайшего тиража
  await expect(page.getByTestId('next-money')).toContainText('на рубль ставки')
  await expect(page.getByTestId('next-least')).toContainText('Наименее вероятно выпадут')
  await expect(next).toContainText('по журналу: ещё нет сверенных прогнозов')
  await expect(page.getByTestId('next-experiment')).toHaveCount(0)   // «эхо ±3» убрано
  await expect(page.getByTestId('analysis-old-version')).toHaveCount(0)
  await page.getByTestId('tab-methods').click()
  await expect(page.getByTestId('methods-prediction')).toContainText('Прогноз на тираж №13896')
  // в таблице сначала 10 лучших методов — контроль может оказаться ниже
  await page.getByRole('button', { name: /Показать все методы/ }).click()
  await expect(page.getByTestId('models-table')).toContainText('Случайный выбор (контроль)')
  await expect(page.getByTestId('method-edge')).toContainText('Что исключено')
  // наименее вероятные числа: анти-методы с проверкой в обратную сторону
  await expect(page.getByTestId('least')).toContainText('Наименее вероятные числа на тираж №13896')
  await page.getByRole('button', { name: 'Как анти-методы угадывали на истории' }).click()
  await expect(page.getByTestId('least-table')).toContainText('Консенсус наименее вероятных')
  await expect(page.getByTestId('methods-by-mechanism')).toContainText('лототрон')
  await page.getByTestId('tab-overview').click()
  // лототрон в ровный час (есть видео), ГСЧ — «с секундами»: в моке 4 из 10 слотов — ровный час
  await expect(page.getByTestId('mechanisms')).toContainText('Лототрон — 600 тиражей')
  await expect(page.getByTestId('mechanisms')).toContainText('ГСЧ — 899 тиражей')
  await expect(page.getByTestId('detectable')).toContainText('чаще нормы')
  await expect(page.getByTestId('drift')).toContainText('Дрейфа нет')
  await expect(page.getByTestId('repeats')).toContainText('Повторы по позициям выпадения')
  await expect(page.getByTestId('repeats')).toContainText('Сдвинутое число на сдвинутой позиции')
  // порядок из хаоса: лототрон и ГСЧ — отдельные наборы тиражей
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-chaos').click()
  // Выбор вкладки в меню «Скрытое» должен автоматически закрыть меню.
  await expect(page.locator('.hidden-tabs[open]')).toHaveCount(0)
  await expect(page.getByTestId('chaos-conclusion')).toContainText('Лототрон (600 тиражей)')
  await expect(page.getByTestId('chaos-conclusion')).toContainText('ГСЧ (899 тиражей)')
  await expect(page.getByTestId('chaos-prediction')).toContainText('Прогноз на тираж №13896')
  await expect(page.getByTestId('chaos-group-R')).toContainText('порядка нет')
  await expect(page.getByTestId('chaos-checks-L')).toContainText('Нелинейная предсказуемость')
  await expect(page.getByTestId('chaos-methods-R')).toContainText('Аналоги последнего тиража')
  await page.getByText('Как это устроено').click()
  await expect(page.getByTestId('chaos-about')).toContainText('Такенса')
  await page.screenshot({ path: 'tests/e2e/.data/chaos.png', fullPage: true })

  // Полное переобучение: первые 200 тиражей — обучение, все последующие — walk-forward проверка.
  await page.getByTestId('tab-overview').click()
  await page.getByTestId('run-full-retraining').click()
  await expect(page.getByTestId('tab-retrained')).toBeVisible({ timeout: 240_000 })
  await page.getByTestId('tab-retrained').click()
  await expect(page.getByTestId('retrained-panel')).toBeVisible()
  await expect(page.getByTestId('retrained-methods')).toBeVisible({ timeout: 240_000 })
  await expect(page.getByTestId('retrained-panel')).toContainText('Первые 200 тиражей')
  await expect(page.getByTestId('retrained-methods')).toContainText('Онлайн-логрегрессия')
  await expect(page.getByTestId('retrained-methods')).toContainText('Угадано до')
  await expect(page.getByTestId('retrained-methods')).toContainText('Угадано после')
  await expect(page.getByTestId('retrained-methods')).toContainText('Порядок из хаоса')
})

test('правила игры со stoloto.ru и ожидаемый возврат ближайшего тиража', async ({ page }) => {
  await page.goto('/games/4x20')
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-rules').click()
  const rules = page.getByTestId('rules')
  await expect(rules).toContainText('10:00 (лототрон)')
  await expect(page.getByTestId('rules-mechanism')).toContainText('лототрон и генератор случайных чисел')
  await expect(page.getByTestId('rules-table')).toContainText('Суперприз')
  await expect(page.getByTestId('rules-table')).toContainText('4 + 3')
  await expect(page.getByTestId('rules-superprize')).toContainText('300 000 000 ₽')
  await expect(page.getByTestId('rules-return')).toHaveText(/\d,\d+/)
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-odds').click()
  await expect(page.getByTestId('next-draw-return')).toContainText('Ближайший тираж №13896')
})

test('режим Бога: запуск, промежуточный и итоговый результат', async ({ page }) => {
  await page.goto('/games/4x20')
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-god').click()
  // поля бюджета нет: режим работает до исчерпания перебора (не дольше 8 часов)
  await expect(page.getByTestId('budget')).toHaveCount(0)
  await page.getByTestId('run-god').click()
  await expect(page.getByTestId('god-progress')).toBeVisible()
  await expect(page.getByTestId('run-god')).toBeVisible({ timeout: 400_000 })
  const result = page.getByTestId('god-result')
  await expect(result).toContainText('Завершено: перебор исчерпан')
  await expect(result).toContainText('Стратегия «Лидер за всю историю»')
  await expect(result).toContainText('Прогноз на тираж №13896')
  await expect(page.getByTestId('timeline').locator('tbody tr')).toHaveCount(30)
})

test('журнал прогнозов: запись до тиража и сверка после загрузки', async ({ page, request }) => {
  await page.goto('/games/4x20')
  await page.getByTestId('tab-journal').click()
  const entries = page.getByTestId('journal-entries')
  // в журнале — активные методы: Ф, К, Б, Н
  await expect(entries).toContainText('8 источников')       // Ф, К, Б, Н, Ф2, К2, Б2, Н2
  // «Обзор»: числа, которые есть у каждого метода (Ф, К, Б), обведены; Н в сравнении не участвует
  await page.getByTestId('tab-overview').click()
  const card = page.getByTestId('next-card')
  await expect(page.getByTestId('next-godmode')).toContainText('Переобучаемый режим')
  await expect(page.getByTestId('next-common')).toContainText('(Ф, К, Б)')
  // версия 2 — отдельным блоком: Ф2, К2, Б2, Н2; в подсветке общих чисел не участвует
  const nextData = await (await request.get('/api/games/4x20/next')).json()
  const v2 = page.getByTestId('next-v2')
  const expected = ['final_v2', 'consensus_v2', 'godmode_v2', 'least_v2']
  expect(nextData.mechanism).toBe('L')
  expect(nextData.v2.map((s: {source: string}) => s.source)).toEqual(expected)
  for (const id of expected) await expect(card.getByTestId(`next-${id}`)).toBeVisible()
  await expect(v2.locator('[data-common]')).toHaveCount(0)
  const shared = nextData.common.flat().length
  expect(nextData.sources.map((s: { source: string }) => s.source)).toEqual(['final', 'analysis_consensus', 'godmode'])
  const unique = (rows: { numbers: number[][] }[]) => new Set(rows.map(r =>
    JSON.stringify(r.numbers.map(b => [...b].sort((a,b) => a-b))))).size
  await expect(card.locator('.next-sources [data-common]')).toHaveCount(shared * unique(nextData.sources))
  await expect(card.locator('.next-sources .next-source')).toHaveCount(unique([...nextData.sources, ...nextData.v2]))
  await expect(page.getByTestId('next-least').locator('[data-common]')).toHaveCount(0)
  // архив: Л, З, Х считаются только по кнопке в автоанализе — прогноз появляется в блоке «Архив» и в журнале
  const cov = page.getByTestId('coverage-archive')
  await expect(cov).toContainText('ЛМА — Лучший метод анализа')
  await cov.getByTestId('archive-run').click()
  await expect(cov.getByTestId('archive-run')).toHaveText('Считаю архивные методы…')
  await expect(page.getByTestId('next-archive')).toBeVisible({ timeout: 300_000 })
  await expect(page.getByTestId('next-archive')).toContainText('Лучший метод анализа, Золотая середина, Порядок из хаоса')
  await page.getByTestId('next-archive').locator('summary').click()
  await expect(page.getByTestId('next-chaos')).toContainText('Порядок из хаоса')
  // архивные методы на «Ф» и общие числа не влияют
  const after = await (await request.get('/api/games/4x20/next')).json()
  expect(after.common).toEqual(nextData.common)
  expect(after.sources[0].numbers).toEqual(nextData.sources[0].numbers)
  await page.screenshot({ path: 'tests/e2e/.data/overview-next.png', fullPage: true })
  await page.getByTestId('tab-journal').click()
  // «Все»: одна строка на тираж, по нажатию — прогнозы одиннадцати источников (восемь активных — две версии — и три архивных)
  await expect(page.getByTestId('journal-draw')).toHaveCount(1)
  await expect(entries).toContainText('ждёт тиража')
  await expect(entries).toContainText('№13896')
  await expect(entries).toContainText('11 источников')
  await expect(entries.locator('thead th').filter({ hasText: 'Статус' })).toHaveCount(0)
  await page.getByTestId('journal-draw').click()
  await expect(page.getByTestId('journal-source-row')).toHaveCount(11)
  await expect(entries).toContainText('Порядок из хаоса')
  await expect(entries).toContainText('Золотая середина')
  await page.getByTestId('journal-draw').click()
  await expect(page.getByTestId('journal-source-row')).toHaveCount(0)
  await page.getByRole('button', { name: 'Порядок из хаоса' }).click()
  await expect(entries.locator('tbody tr')).toHaveCount(1)
  await page.getByRole('button', { name: 'Все', exact: true }).click()

  // тираж №13896 «состоялся» — загружаем его
  expect((await (await request.get(`${MOCK}/__release`)).json()).released).toEqual([13896])
  const job = await runJob(request, { kind: 'fetch', game: '4x20' })
  expect(job.status).toBe('done')
  expect(job.games['4x20'].journal_checked).toBe(11)

  await page.reload()
  await page.getByTestId('tab-journal').click()
  await expect(entries).toContainText('сверен')
  await expect(entries).not.toContainText('ждёт тиража')
  const journalPayload = await (await request.get('/api/games/4x20/journal')).json() as { entries: Array<{ draw_no: number; draw_date?: string; mechanism?: 'L' | 'R'; status?: string; actual?: number[][]; numbers?: number[][] }> }
  const checkedDraw = journalPayload.entries.find((entry) => entry.draw_no === 13896 && entry.draw_date && entry.mechanism)
  expect(checkedDraw).toBeTruthy()
  const drawTime = checkedDraw!.draw_date!.match(/(\d{2}:\d{2})/)?.[1]
  expect(drawTime).toBeTruthy()
  const checkedEntries = journalPayload.entries.filter((entry) => entry.draw_no === 13896 && entry.status === 'checked')
  const actual = checkedEntries.find((entry) => entry.actual)?.actual ?? []
  const missedCount = actual.reduce((count, block, index) => count + block.filter((number) =>
    !checkedEntries.some((entry) => entry.numbers?.[index]?.includes(number))).length, 0)
  await expect(page.getByTestId('journal-draw').filter({ hasText: '№13896' }).locator('.journal-actual [data-missed]')).toHaveCount(missedCount)
  const timeFilter = page.getByTestId(`journal-time-${drawTime!.replace(':', '-')}`)
  await timeFilter.click()
  await expect(timeFilter).toHaveAttribute('aria-pressed', 'true')
  const unavailableMechanism = checkedDraw!.mechanism === 'L' ? 'R' : 'L'
  await expect(page.getByTestId(`journal-mechanism-${unavailableMechanism}`)).toBeDisabled()
  await page.getByTestId('journal-clear-draw-filters').click()
  await page.getByTestId('journal-draw').click()
  await expect(page.getByTestId('journal-source-row').filter({ hasText: 'сверен' })).toHaveCount(11)
  const summary = page.getByTestId('journal-summary')
  // строка метода первой версии: «Режим Бога», но не «Переобучаемый режим v2»
  const v1row = (title: string) => summary.locator('tr').filter({ hasText: new RegExp(`^${title}(?! v2)`) })
  await expect(v1row('Наименее вероятные')).toContainText('цель — выпасть реже случайного')
  for (const title of ['Лучший метод анализа', 'Консенсус методов', 'Переобучаемый режим', 'Порядок из хаоса', 'Золотая середина', 'Финальное предсказание', 'Наименее вероятные']) {
    await expect(v1row(title).locator('td').nth(1)).toHaveText('1')
  }
  for (const title of ['Консенсус v2', 'Переобучаемый режим v2', 'Финальное предсказание v2', 'Наименее вероятные v2']) {
    await expect(summary.locator('tr', { hasText: title }).locator('td').nth(1)).toHaveText('1')
  }
  await page.screenshot({ path: 'tests/e2e/.data/journal.png', fullPage: true })
})

test('статистика: анализ за период, доверие к методам и «По методам» по играм', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('link', { name: 'Статистика' }).click()
  // по игре — раскрывающийся блок; до анализа в нём только журнал: у одиннадцати источников по одному прогнозу
  const game = page.getByTestId('stats-game').filter({ hasText: '4 из 20' })
  await expect(game).toContainText('анализ за период не проводился')
  await expect(game.getByTestId('journal-methods')).toBeHidden()
  await game.locator('summary').click()
  await expect(game.getByTestId('journal-row')).toHaveCount(11)
  await expect(game.getByTestId('journal-row').filter({ hasText: /^Наименее вероятные(?! v2)/ })).toContainText('цель — выпасть реже')
  await expect(game).toContainText('нужно от 30 прогнозов')
  await expect(page.getByTestId('retro-status')).toContainText('ещё не проводился')
  await expect(page.getByTestId('trust-empty')).toBeVisible()
  await page.getByTestId('stats-watch-block').locator('summary').click()
  await expect(page.getByTestId('stats-watch-empty')).toBeVisible()

  // «Провести анализ за …»: выбор периода, запуск всех методов на всех играх (в тестах — без режима Бога)
  await page.getByTestId('trust-period').selectOption('3')
  await expect(page.getByTestId('retro-run')).toHaveText('Провести анализ за 3 дня')
  await page.getByTestId('retro-run').click()
  await expect(game.getByTestId('trust-table')).toBeVisible({ timeout: 300_000 })
  await expect(page.getByTestId('retro-status')).toContainText('за 3 дн.')
  // кнопка обновила оба раздела игры: рейтинг доверия (у «наименее вероятных» шкала обратная) …
  await expect(game.getByTestId('stats-top')).toContainText('выше всех доверие')
  await expect(game.getByTestId('trust-row').filter({ hasText: /Наименее вероятные(?! v2)/ })).toContainText('чем меньше выпало')
  await expect(game.getByTestId('trust-table')).toContainText('Золотая середина')
  // архивные методы помечены; под «Разницей» — честная рамка
  await expect(game.getByTestId('trust-row').filter({ hasText: 'Золотая середина' })).toContainText('архив')
  await expect(game.getByTestId('trust-row').filter({ hasText: 'Консенсус методов' })).not.toContainText('архив')
  await expect(game.getByTestId('trust-row').first().getByTestId('honest-frame')).toBeVisible()
  // версия 2 против первой: анализ за период посчитал v2 на всём архиве — парное сравнение по методам
  const cmp = page.getByTestId('v2-compare')
  await expect(cmp.getByTestId('v2-tally')).toContainText('v2 лучше — ')
  await cmp.locator('summary').click()
  await expect(cmp.getByTestId('v2-row').filter({ hasText: 'Консенсус методов' }).first()).toContainText(/v2 лучше|v2 хуже|не отличаются|рано судить/)
  const v2api = (await (await page.request.get('/api/stats')).json()).v2
  expect(v2api.games.find((g: { slug: string }) => g.slug === '4x20').pairs.map((p: { v1: string }) => p.v1)).toEqual(['final', 'analysis_consensus', 'godmode', 'least'])
  // … и «По методам» за тот же период: десятки тиражей вместо одного журнального прогноза
  await expect(game).toContainText('половина и больше — от 4 из 8')
  const periodRow = game.getByTestId('stats-row').filter({ hasText: 'Золотая середина' })
  await expect(periodRow).toBeVisible()
  expect(Number((await periodRow.locator('td').nth(1).innerText()).replace(/\s/g, ''))).toBeGreaterThan(5)
  // в тестовом «Топ-3» три цифры: 2 из 3 случайно — около 3%, считается по порогу (в настоящем — 12 позиций)
  await expect(page.getByTestId('stats-game').filter({ hasText: 'Топ-3' })).toContainText('от 2 из 3')
  await page.screenshot({ path: 'tests/e2e/.data/stats.png', fullPage: true })

  // та же статистика — вкладкой на странице игры: блок этой игры сразу раскрыт
  await page.goto('/games/4x20')
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-stats').click()
  const tab = page.getByTestId('stats-tab')
  await expect(tab.getByTestId('stats-game')).toHaveCount(1)
  await expect(tab.getByTestId('trust-table')).toBeVisible()
  await expect(tab.getByTestId('journal-row')).toHaveCount(11)
  await page.screenshot({ path: 'tests/e2e/.data/stats-tab.png', fullPage: true })
})

test('автоанализ тиражей, «Пересчитать предсказания» и выгрузка прогнозов в цифровом виде', async ({ page, request }) => {
  await page.goto('/games/4x20')
  // автоанализ — по всему архиву: анализ за период уже посчитал историю прогнозов, пропусков нет
  const cov = page.getByTestId('coverage')
  await expect(cov.getByTestId('coverage-ok')).toContainText('пропусков нет')
  const before = await (await request.get('/api/games/4x20/coverage')).json()
  expect(before.built && before.complete).toBe(true)
  expect(before.with_predictions).toBeGreaterThan(before.draws / 2)
  // без истории прогнозов (как сразу после обновления программы) — предложение её посчитать
  const historyFile = path.join(__dirname, '.data', 'history', '4x20.json')
  const saved = fs.readFileSync(historyFile)
  fs.rmSync(historyFile)
  await page.reload()
  await expect(cov.getByTestId('coverage-unbuilt')).toContainText('ещё не посчитаны')
  // «Пересчитать предсказания» — пересчёт только этой игры
  await cov.getByTestId('coverage-fix').click()
  await expect(cov.getByTestId('coverage-fix')).toHaveText('Пересчитываю…')
  await expect(cov.getByTestId('coverage-ok')).toContainText('пропусков нет', { timeout: 300_000 })
  expect(fs.existsSync(historyFile) && saved.length > 0).toBe(true)
  // доверие остальных игр при пересчёте одной не стирается
  const stats = await (await request.get('/api/stats')).json()
  expect(stats.trust.games.map((g: { slug: string }) => g.slug)).toEqual(expect.arrayContaining(['4x20', 'top-3']))

  // выгрузка в цифровом виде: кнопка на вкладке «Журнал прогнозов» с выбором периода
  await expect(cov.getByTestId('coverage-origin')).toContainText('посчитаны задним числом')
  await page.getByTestId('tab-journal').click()
  // журнал показывает все тиражи со всеми методами: и записанные до тиража, и восстановленные анализом (с пометкой)
  await expect(page.getByTestId('journal-retro-note')).toContainText('восстановлены анализом за период')
  const draws = page.getByTestId('journal-draw')
  expect(await draws.count()).toBeGreaterThan(5)
  await draws.nth(4).click()
  await expect(page.getByTestId('journal-source-row').filter({ hasText: 'Лучший метод анализа' })).toContainText('восстановлен анализом за период')
  expect(await page.getByTestId('journal-source-row').count()).toBeGreaterThanOrEqual(5)   // Ф, Л, К, З, Н: режима Бога в тестах нет, «Порядок из хаоса» анализ за период не считает
  await page.getByTestId('digital-period').selectOption('0')
  await expect(page.getByTestId('digital-export')).toHaveAttribute('href', '/api/games/4x20/digital?days=0')
  const res = await request.get('/api/games/4x20/digital?days=0')
  expect(res.headers()['content-disposition']).toContain('prognozy_4x20_all.txt')
  const text = await res.text()
  // строка на метод; в тираже по 0/1 на каждое из 4+4 чисел прогноза, «-» — прогноза нет
  const cell = '(?:[01]{4}/[01]{4}|-)'
  for (const short of ['ФП', 'ЛМА', 'КМ', 'ПиХ', 'ЗС', 'НВ']) {
    expect(text).toMatch(new RegExp(`^${short}: ${cell}(?:; ${cell})*$`, 'm'))
  }
  const nos = text.match(/^Тиражи: (.*)$/m)![1].split('; ').map(Number)
  expect(nos.length).toBeGreaterThan(5)
  expect([...nos].sort((x, y) => x - y)).toEqual(nos)             // от самого дальнего к ближайшему
  expect(text.match(/^ЛМА: (.*)$/m)![1].split('; ')).toHaveLength(nos.length)
  // «все тиражи» — весь архив, по которому есть предсказания, а не только период анализа
  const after = await (await request.get('/api/games/4x20/coverage')).json()
  expect(nos.length).toBe(after.with_predictions)
  const month = (await (await request.get('/api/games/4x20/digital?days=3')).text()).match(/^Тиражи: (.*)$/m)![1].split('; ')
  expect(month.length).toBeLessThan(nos.length)
})

test('шансы: точные вероятности и возврат по введённым призам', async ({ page }) => {
  await page.goto('/games/4x20')
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-odds').click()
  await expect(page.getByTestId('jackpot-odds')).toHaveText('1 из 23 474 025')
  await page.getByTestId('ticket-price').fill('150')
  await page.getByTestId('prize-4+4').fill('10000000')
  await page.getByTestId('prize-2+2').fill('300')
  await expect(page.getByTestId('ev-summary')).toContainText('Ожидаемый выигрыш')
  await expect(page.getByTestId('return')).not.toHaveText('—')
  await page.getByTestId('save-prizes').click()
  await page.reload()
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-odds').click()
  await expect(page.getByTestId('prize-4+4')).toHaveValue('10000000')

  await page.goto('/odds')
  await expect(page.getByTestId('odds-compare')).toContainText('4 из 20')
  await expect(page.getByTestId('odds-compare').locator('tr', { hasText: '4 из 20' })).toContainText('150')
})

test('билеты: непопулярные комбинации и проверка своей', async ({ page }) => {
  await page.goto('/games/6x45plus')
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-tickets').click()
  await page.getByTestId('ticket-count').fill('3')
  await page.getByTestId('generate').click()
  await expect(page.getByTestId('ticket-list').locator('li')).toHaveCount(3)
  await page.getByTestId('check-input').fill('1, 2, 3, 10, 11, 12 | 2')
  await page.getByTestId('check').click()
  await expect(page.getByTestId('check-result')).toContainText('похожа на популярный выбор')
})

test('мои билеты: внесение, сверка с тиражом и денежный итог', async ({ page, request }) => {
  const games = (await (await request.get('/api/games')).json()).games as Array<{ slug: string; last: { no: number } }>
  const last = games.find((g) => g.slug === '4x20')!.last.no
  // билет на уже сыгранный тираж сверяется сразу
  const r = await request.post('/api/my-tickets', { data: { game: '4x20', numbers: '1,2,3,4|5,6,7,8', draw_no: last, price: 150 } })
  expect(r.status()).toBe(200)
  const [checked] = (await r.json()).added
  expect(checked.status).toBe('checked')
  expect(checked.hits_by_block).toHaveLength(2)
  expect((await request.post('/api/my-tickets', { data: { game: '4x20', numbers: '1,2,3' } })).status()).toBe(400)
  expect((await request.post('/api/my-tickets', { data: { game: '../x', numbers: '1' } })).status()).toBe(400)

  // на странице игры — вкладка «Мои билеты»: билет на два ближайших тиража
  await page.goto('/games/4x20')
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-mine').click()
  await expect(page.getByTestId('mt-row')).toHaveCount(1)
  await page.getByTestId('mt-numbers').fill('3, 11, 17, 20 | 2, 9, 14, 19')
  await page.getByTestId('mt-draws').fill('2')
  await page.getByTestId('mt-add').click()
  await expect(page.getByTestId('mt-added')).toContainText(`тиражи №${last + 1}–${last + 2}`)
  await expect(page.getByTestId('mt-row')).toHaveCount(3)
  await expect(page.getByTestId('mt-row').filter({ hasText: 'ждёт тиража' })).toHaveCount(2)

  // общая страница: итог по всем играм, выигрыш вручную, удаление
  await page.goto('/my-tickets')
  await expect(page.getByTestId('mytickets-summary')).toContainText('сверено 1, ждут тиража 2')
  await expect(page.getByTestId('mt-spent')).toContainText('150')
  const row = page.getByTestId('mt-row').filter({ hasText: `№${last}` })
  await row.getByRole('button', { name: 'вписать' }).click()
  await row.getByTestId('mt-won-input').fill('1000')
  await row.getByRole('button', { name: 'сохранить' }).click()
  await expect(page.getByTestId('mt-won')).toContainText('1 000')
  await expect(page.getByTestId('mt-balance')).toContainText('+850')
  await page.getByTestId('mt-row').filter({ hasText: 'ждёт тиража' }).first().getByTestId('mt-delete').click()
  await expect(page.getByTestId('mt-row')).toHaveCount(2)
})

test('экспорт в Excel и CSV', async ({ page, request }) => {
  const xlsx = await request.get('/api/games/4x20/export?format=xlsx')
  expect(xlsx.status()).toBe(200)
  expect(xlsx.headers()['content-type']).toContain('spreadsheetml')
  expect((await xlsx.body()).subarray(0, 2).toString()).toBe('PK')
  const draws = await request.get('/api/games/4x20/export?format=csv&what=draws')
  expect((await draws.text()).split('\n')[0]).toContain('Тираж;Дата;Поле 1;Поле 2')
  expect((await request.get('/api/games/duel/export?format=csv&what=journal')).status()).toBe(404)
  await page.goto('/games/4x20')
  await page.getByTestId('export-menu').click()
  const download = page.waitForEvent('download')
  await page.getByTestId('export-csv-journal').click()
  expect((await download).suggestedFilename()).toBe('4x20_journal.csv')
})

test('режим Бога, запущенный из консоли, виден в приложении', async ({ page }) => {
  const root = path.resolve(__dirname, '../..')
  const python = process.env.PYTHON_BIN || (process.platform === 'win32' ? 'python' : 'python3')
  const lock = path.join(__dirname, '.data', 'results', '4x20', 'godmode.lock')
  const child = spawn(python, [path.join(root, 'python', 'lp.py'), 'godmode', '--game', '4x20', '--budget', '1'], {
    cwd: root, env: { ...process.env, LOTTERY_DATA_DIR: path.join(__dirname, '.data') }, stdio: 'ignore',
  })
  try {
    await expect.poll(() => fs.existsSync(lock), { timeout: 30_000 }).toBe(true)
    await page.goto('/games/4x20')
    await page.getByTestId('tab-hidden').click()
    await page.getByTestId('tab-god').click()
    await expect(page.getByTestId('god-progress')).toContainText('Запущено вне приложения', { timeout: 30_000 })
    await expect(page.getByTestId('god-result')).toContainText('Завершено', { timeout: 180_000 })
  } finally {
    child.kill()
  }
})

test('всеобъемлющий режим Бога: все игры по очереди с 1000-го тиража', async ({ page }) => {
  page.on('dialog', (d) => d.accept())
  await page.goto('/')
  await page.getByTestId('godmode-all-start').click()
  const table = page.getByTestId('godmode-all-table')
  await expect(table).toContainText('4 из 20')
  await expect(page.getByTestId('godmode-all-status')).toContainText('Проход завершён', { timeout: 400_000 })
  await expect(table.locator('tr', { hasText: '4 из 20' })).toContainText('готово')
  await expect(table.locator('tr', { hasText: '4 из 20' })).toContainText('№1')
  // в Топ-3 меньше 1060 тиражей — в проход не вошла
  await page.getByRole('button', { name: /Не вошли/ }).click()
  await expect(page.getByTestId('godmode-all')).toContainText('Топ-3: тиражей 600')
  await page.goto('/games/4x20')
  await page.getByTestId('tab-hidden').click()
  await page.getByTestId('tab-god').click()
  await expect(page.getByTestId('god-result')).toContainText('Стратегия «Лидер за всю историю»')
})

test('автозапуск: цикл из приложения', async ({ page }) => {
  await page.goto('/')
  await page.getByTestId('run-auto').click()
  await expect(page.getByTestId('auto-status')).toContainText('готово', { timeout: 400_000 })
  // цикл сделал резервную копию журнала и билетов
  await expect(page.getByTestId('backup-status')).toContainText('последняя')
  await page.goto('/games/4x20')
  await page.getByTestId('tab-journal').click()
  await expect(page.getByTestId('journal-entries')).toContainText('№13897')
  // в автозапуске у игры есть прогнозы активных методов обеих версий: Ф, К, Б, Н и Ф2, К2, Б2, Н2; архивные (Л, З, Х) цикл не считает
  await page.getByTestId('journal-draw').filter({ hasText: '№13897' }).click()
  await expect(page.getByTestId('journal-source-row')).toHaveCount(8)
  for (const title of ['Лучший метод анализа', 'Золотая середина', 'Порядок из хаоса']) {
    await expect(page.getByTestId('journal-source-row').filter({ hasText: title })).toHaveCount(0)
  }
  // «Находки»: цикл проверил заранее записанное правило — на тестовых данных подтверждённых нет
  await page.goto('/stats')
  await expect(page.getByTestId('findings-status')).toHaveText('подтверждённых нет')
  await expect(page.getByTestId('findings')).toContainText('не меньше 5 000 прогнозов')
  // журнал хранится в компактном виде: описание полей — один раз в шапке файла
  const stored = JSON.parse(fs.readFileSync(path.join(__dirname, '.data', 'journal', '4x20.json'), 'utf8'))
  expect(stored.format).toBe(2)
  expect(stored.entries.every((e: { blocks: unknown }) => typeof e.blocks === 'number')).toBe(true)
})

test('устаревшая игра: анализ есть, в журнал не пишется', async ({ page }) => {
  await page.goto('/games/duel')
  await page.getByTestId('run-analysis').click()
  await expect(page.getByTestId('overview')).toBeVisible({ timeout: 120_000 })
  await page.getByTestId('tab-journal').click()
  await expect(page.getByTestId('journal')).toContainText('Журнал пуст')
})

test('игры без выбора чисел убраны из программы', async ({ page }) => {
  // бинго: числа в билете напечатаны заранее — страницы игры нет
  const res = await page.goto('/games/ruslotto')
  expect(res?.status()).toBe(404)
  await page.goto('/odds')
  await expect(page.getByText('Русское лото')).toHaveCount(0)
})

test('цифровая игра разбирается по позициям', async ({ page }) => {
  await page.goto('/games/top-3')
  await page.getByTestId('run-analysis').click()
  await expect(page.getByTestId('overview')).toContainText('Позиция 1: 1 из 0–9', { timeout: 120_000 })
})

test('API отклоняет некорректные запросы', async ({ request }) => {
  expect((await request.get('/api/games/..%2Fetc')).status()).toBe(404)
  expect((await request.get('/api/games/..%2Fetc/journal')).status()).toBe(400)
  expect((await request.post('/api/jobs', { data: { kind: 'rm', game: '4x20' } })).status()).toBe(400)
  expect((await request.post('/api/jobs', { data: { kind: 'godmode', game: '4x20', budget: 9999 } })).status()).toBe(400)
  expect((await request.post('/api/jobs', { data: { kind: 'analyze', game: '../x' } })).status()).toBe(400)
  expect((await request.get('/games/nope-game')).status()).toBe(404)
})
