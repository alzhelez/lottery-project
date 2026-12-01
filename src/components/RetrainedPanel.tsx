import { BlockBalls } from './Balls'
import { nf, num, pct, pval } from './format'

interface MethodRow {
  key: string; title: string; family: string; control: boolean; n: number
  mean_hits: number; baseline: number; excess_pct: number; p_better: number; p_adjusted?: number; direction?: 'lower' | 'higher'
  before?: { n: number; mean_hits?: number; excess_pct?: number } | null
}
interface TimelineRow {
  no: number; date: string; actual: number[][]
  methods: Array<{ key: string; title: string; numbers: number[][]; hits: number }>
}
export interface RetrainedResult {
  status: 'ok' | 'insufficient'
  message?: string
  generated_at?: string
  draws?: number
  training?: { count: number; from_no: number; to_no: number }
  evaluation?: { count: number; from_no: number; to_no: number; baseline_mean: number }
  methods?: MethodRow[]
  best?: string
  next?: Array<{ key: string; title: string; numbers: number[][] }>
  timeline?: TimelineRow[]
  timeline_note?: string
  analysis_conclusion?: string
  comparison?: { protocol: string; before_methods: number; after_methods: number }
}

export function RetrainedPanel({ result }: { result: RetrainedResult }) {
  if (result.status !== 'ok' || !result.evaluation || !result.training) {
    return <section className="panel"><p className="empty">{result.message ?? 'Недостаточно данных для переобучения.'}</p></section>
  }
  const methods = result.methods ?? []
  const timeline = result.timeline ?? []
  return (
    <section className="panel" data-testid="retrained-panel">
      <h2>Полное переобучение завершено</h2>
      <p className="muted small">
        Первые {nf.format(result.training.count)} тиражей использованы как начальный обучающий отрезок
        (№{result.training.from_no}–{result.training.to_no}). Каждый последующий тираж от №{result.evaluation.from_no}
        до №{result.evaluation.to_no} был спрогнозирован только по более ранним данным и затем проверен.
        Всего проверено {nf.format(result.evaluation.count)} тиражей.
      </p>
      <div className="callout">
        Случайный выбор в среднем угадывает {num(result.evaluation.baseline_mean, 3)} числа за тираж.
        Это контрольная математическая база, а не прогноз.
      </div>
      <h3>Сравнение методов до и после переобучения</h3>
      <p className="muted small">До — базовый набор стандартных методов; после — расширенный набор со всеми экспертными и архивными моделями. Обе версии проверены на одном отрезке после первых 200 тиражей. Для новых методов, которых не было в базовом наборе, в колонке «До» стоит прочерк.</p>
      {result.comparison?.protocol && <p className="muted small">{result.comparison.protocol}</p>}
      <div className="table-wrap">
        <table className="data" data-testid="retrained-methods">
          <thead><tr><th>Метод</th><th className="r">Тиражей</th><th className="r">Угадано до</th><th className="r">Угадано после</th><th className="r">Изменение</th><th className="r">Отрыв до</th><th className="r">Отрыв после</th><th className="r">p после</th><th className="r">p с поправкой</th></tr></thead>
          <tbody>
            {methods.map((m) => (
              <tr key={m.key} className={m.key === result.best ? 'best' : m.control ? 'control' : ''}>
                <td>{m.title}{m.key === result.best && <span className="sub"> лучший отрыв от случайного</span>}</td>
                <td className="r num">{nf.format(m.n)}</td>
                <td className="r num">{m.before?.mean_hits == null ? '—' : num(m.before.mean_hits, 3)}</td>
                <td className="r num">{num(m.mean_hits, 3)}</td>
                <td className="r num">{m.before?.mean_hits == null ? '—' : (m.mean_hits - m.before.mean_hits >= 0 ? '+' : '') + num(m.mean_hits - m.before.mean_hits, 3)}</td>
                <td className="r num">{m.before?.excess_pct == null ? '—' : pct(m.before.excess_pct)}</td>
                <td className="r num"><span className="sub">{m.direction === 'lower' ? 'реже' : 'чаще'}</span> {pct(m.excess_pct)}</td>
                <td className="r num">{m.control ? '—' : pval(m.p_better)}</td>
                <td className="r num">{m.control ? '—' : pval(m.p_adjusted ?? m.p_better)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">
        Для анти-методов положительный отрыв означает меньше попаданий, для остальных — больше. p — приближённая односторонняя оценка против случайного выбора; поправка Холма учитывает число проверенных методов.
        Даже значимый результат на истории не гарантирует преимущество на будущих тиражах.
      </p>
      {result.analysis_conclusion && <p className="muted small">{result.analysis_conclusion}</p>}
      <h3>Прогнозы на следующий тираж</h3>
      <div className="next-sources">
        {(result.next ?? []).map((m) => (
          <div className="next-source" key={m.key}>
            <b>{m.title}</b><BlockBalls blocks={m.numbers} size="md" />
          </div>
        ))}
      </div>
      <h3>Потиражная проверка</h3>
      <p className="muted small">{result.timeline_note}</p>
      <div className="table-wrap">
        <table className="data" data-testid="retrained-timeline">
          <thead><tr><th>Тираж</th><th>Выпало</th><th>Методы и результат</th></tr></thead>
          <tbody>
            {timeline.map((draw) => (
              <tr key={draw.no}>
                <td>№{draw.no}<span className="sub">{draw.date}</span></td>
                <td><BlockBalls blocks={draw.actual} tone="actual" size="sm" /></td>
                <td>
                  <details>
                    <summary className="link-btn">Показать {draw.methods.length} методов</summary>
                    <div className="table-wrap">
                      <table className="data compact">
                        <thead><tr><th>Метод</th><th>Прогноз</th><th className="r">Угадано</th></tr></thead>
                        <tbody>{draw.methods.map((m) => (
                          <tr key={m.key}><td>{m.title}</td><td><BlockBalls blocks={m.numbers} actual={draw.actual} size="sm" /></td><td className="r num">{m.hits}</td></tr>
                        ))}</tbody>
                      </table>
                    </div>
                  </details>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
