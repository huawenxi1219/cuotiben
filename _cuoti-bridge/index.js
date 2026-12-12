/**
 * 池鱼错题桥：让对话直接读写电脑上的错题数据。
 *
 * 数据来自本机「池鱼错题电脑工作台」的 HTTP 服务（默认 http://127.0.0.1:8766）。
 * 只做桥，不做 UI。不依赖 dsh 内部包（工具定义直接用 JSON Schema）。
 */
import { writeFile } from 'node:fs/promises'

export const inject = ['tools']

const DEFAULT_BASE = 'http://127.0.0.1:8766'

function pad3(v) {
  return String(v ?? '').padStart(3, '0')
}

function obj(props, required) {
  const schema = { type: 'object', properties: props, additionalProperties: false }
  if (required && required.length) schema.required = required
  return schema
}

function out() {
  return {
    schema: { type: 'string' },
    render: (_args, value) => [{ type: 'text', text: String(value) }],
  }
}

export function apply(ctx, config) {
  const base = (config && config.baseUrl) || DEFAULT_BASE

  async function api(path, opts) {
    let r
    try {
      r = await fetch(base + path, opts)
    } catch (e) {
      throw new Error('连不上电脑工作台（' + base + '）：请确认工作台开着。' + (e && e.message ? ' ' + e.message : ''))
    }
    if (!r.ok) {
      const body = await r.text().catch(() => '')
      throw new Error('工作台返回 HTTP ' + r.status + '：' + body.slice(0, 200))
    }
    return r.json()
  }

  ctx.tools.register({
    name: 'cuoti_list',
    description: '列出池鱼错题本里的错题（可按学科/状态/未打印筛选）。返回编号、学科、状态、题干摘要和 id。',
    parameters: obj({
      subject: { type: 'string', description: '学科，如 物理；省略表示全部' },
      status: { type: 'string', description: '状态：未解决 / 待查 / 已解决；省略表示全部' },
      unprinted_only: { type: 'boolean', description: '只看还没打印过的' },
      limit: { type: 'number', description: '最多返回多少条，默认 30，上限 200' },
    }),
    output: out(),
    async execute(args) {
      const st = await api('/api/state')
      let rows = st.errors || []
      if (args.subject) rows = rows.filter((e) => e.subject === args.subject)
      if (args.status) rows = rows.filter((e) => e.status === args.status)
      if (args.unprinted_only) rows = rows.filter((e) => !e.printed)
      const n = Math.max(1, Math.min(Number(args.limit) || 30, 200))
      const total = rows.length
      rows = rows.slice(0, n)
      if (!rows.length) return '没有符合条件的错题。'
      const lines = rows.map(
        (e) =>
          `${pad3(e.no)} [${e.subject}] ${e.status}${e.printed ? ' 已印' : ''} | ${String(e.title || '').slice(0, 60)} | id=${e.id}`,
      )
      const more = total > rows.length ? `\n（共 ${total} 条，只显示前 ${rows.length} 条）` : `\n（共 ${total} 条）`
      return lines.join('\n') + more
    },
  })

  ctx.tools.register({
    name: 'cuoti_get',
    description: '读取一道错题的完整内容：题干、错因、我的理解、标准答案。',
    parameters: obj({ id: { type: 'string', description: '错题 id，来自 cuoti_list 返回的 id' } }, ['id']),
    output: out(),
    async execute(args) {
      const st = await api('/api/state')
      const e = (st.errors || []).find((x) => x.id === args.id)
      if (!e) throw new Error('没找到这条错题：' + args.id)
      return [
        `编号 ${pad3(e.no)}  学科 ${e.subject || '—'}  状态 ${e.status || '—'}  时间 ${e.time || '—'}`,
        `题干：${e.title || '（空）'}`,
        `错因：${e.mistake || '（空）'}`,
        `我的理解：${e.idea || '（空）'}`,
        `标准答案：${e.answer || '（空）'}`,
      ].join('\n')
    },
  })

  ctx.tools.register({
    name: 'cuoti_update',
    description: '修改一条错题的字段（状态、错因、我的理解、答案、学科、题干）。只改传入的字段。',
    parameters: obj(
      {
        id: { type: 'string', description: '错题 id' },
        status: { type: 'string', description: '未解决 / 待查 / 已解决' },
        mistake: { type: 'string', description: '错因：当时卡在哪' },
        idea: { type: 'string', description: '我的理解：用自己的人话讲一遍' },
        answer: { type: 'string', description: '标准答案 / 解题过程' },
        subject: { type: 'string', description: '学科' },
        original: { type: 'string', description: '题干' },
      },
      ['id'],
    ),
    output: out(),
    async execute(args) {
      const fields = {}
      for (const k of ['status', 'mistake', 'idea', 'answer', 'subject', 'original']) {
        if (typeof args[k] === 'string') fields[k] = args[k]
      }
      if (!Object.keys(fields).length) throw new Error('没有要修改的字段')
      await api('/api/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: args.id, fields }),
      })
      return '已更新 ' + args.id + '：' + Object.keys(fields).join('、')
    },
  })

  ctx.tools.register({
    name: 'cuoti_export',
    description: '把错题排成 A4 打印稿并导出 PDF，返回文件路径。',
    parameters: obj({
      mode: {
        type: 'string',
        description: 'remind=提醒卡（只记错因）/ answer=答案版 / question=题目版（带留白）；默认 remind',
      },
      subject: { type: 'string', description: '学科，省略为全部' },
      per_page: { type: 'number', description: '每页题数 1/2/3/4/6，0=自动填满（默认）' },
      out: { type: 'string', description: '输出 PDF 路径；省略时存到 C:\\myapp\\_pcwork\\错题卡_导出.pdf' },
    }),
    output: out(),
    async execute(args) {
      const q = new URLSearchParams()
      q.set('mode', args.mode || 'remind')
      if (args.subject) q.set('subject', args.subject)
      q.set('per_page', String(args.per_page ?? 0))
      const r = await fetch(base + '/export/pdf?' + q.toString())
      if (!r.ok) throw new Error('导出失败 HTTP ' + r.status)
      const buf = Buffer.from(await r.arrayBuffer())
      const output = args.out || 'C:\\myapp\\_pcwork\\错题卡_导出.pdf'
      await writeFile(output, buf)
      return `已导出 PDF（${Math.round(buf.length / 1024)} KB）：${output}`
    },
  })
}
