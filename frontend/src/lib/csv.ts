type Columns = { key: string; label: string }[]

/** Rows as CSV text. A note line goes first so the data's provenance travels with the file. */
export function csvText(columns: Columns, rows: Record<string, any>[], note?: string): string {
  const cell = (v: unknown) => {
    if (v == null) return ''
    let s = String(v)
    // Text from the public must not run as a formula when the file is opened in a spreadsheet.
    if (typeof v === 'string' && /^\s*[=+\-@\t\r]/.test(s) && !/^[+-]?\d+(\.\d+)?$/.test(s)) s = `'${s}`
    return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  return [
    ...(note ? [cell(`# ${note}`)] : []),
    columns.map((c) => cell(c.label)).join(','),
    ...rows.map((r) => columns.map((c) => cell(r[c.key])).join(',')),
  ].join('\r\n')
}

export function downloadCsv(filename: string, columns: Columns, rows: Record<string, any>[], note?: string) {
  const blob = new Blob(['﻿' + csvText(columns, rows, note)], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
