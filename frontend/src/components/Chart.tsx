import createPlotlyComponent from 'react-plotly.js/factory'
// @ts-expect-error: the minified dist bundle has no type declarations
import Plotly from 'plotly.js-basic-dist-min'
import type { Data, Layout } from 'plotly.js'
import { CHART_INK, useTheme } from '../lib/theme'

const Plot = createPlotlyComponent(Plotly)

/** Plotly with the platform's chart conventions: recessive axes, hover on every mark, one y-axis. */
export function Chart({ data, layout = {}, height = 260 }: { data: Data[]; layout?: Partial<Layout>; height?: number }) {
  const theme = useTheme().theme
  const ink = CHART_INK[theme]
  if (theme === 'dark') {
    // Pages draw reference lines in the light theme's ink; swap them so they stay visible on the dark surface.
    const swap = <T,>(v: T): T => JSON.parse(JSON.stringify(v).replaceAll('"#15212b"', `"${ink.text}"`).replaceAll('"#cfd6dd"', `"${ink.line}"`))
    data = swap(data)
    layout = swap(layout)
  }
  const axis = {
    gridcolor: ink.grid,
    linecolor: ink.line,
    zerolinecolor: ink.line,
    tickfont: { size: 11, color: ink.axis },
    title: { font: { size: 11, color: ink.axis } },
    automargin: true,
  }
  const base: Partial<Layout> = {
    height,
    margin: { l: 48, r: 12, t: 8, b: 36 },
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: 'Inter, Segoe UI, system-ui, sans-serif', size: 12, color: ink.text },
    hovermode: 'x unified',
    hoverlabel: { bgcolor: ink.hoverBg, bordercolor: ink.line, font: { size: 12, color: ink.text } },
    legend: { orientation: 'h', y: 1.12, x: 0, font: { size: 11, color: ink.text } },
    bargap: 0.25,
    ...layout,
    xaxis: { ...axis, ...(layout.xaxis ?? {}) },
    yaxis: { ...axis, rangemode: 'tozero', ...(layout.yaxis ?? {}) },
  }
  return (
    <Plot
      data={data}
      layout={base}
      config={{ displaylogo: false, responsive: true, modeBarButtonsToRemove: ['lasso2d', 'select2d', 'autoScale2d'] }}
      style={{ width: '100%' }}
      useResizeHandler
    />
  )
}
