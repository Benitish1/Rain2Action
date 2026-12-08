import createPlotlyComponent from 'react-plotly.js/factory'
// @ts-expect-error: the minified dist bundle has no type declarations
import Plotly from 'plotly.js-basic-dist-min'
import type { Data, Layout } from 'plotly.js'

const Plot = createPlotlyComponent(Plotly)

const AXIS = {
  gridcolor: '#edf1f4',
  linecolor: '#cfd6dd',
  zerolinecolor: '#cfd6dd',
  tickfont: { size: 11, color: '#4f5d69' },
  title: { font: { size: 11, color: '#4f5d69' } },
  automargin: true,
}

/** Plotly with the platform's chart conventions: recessive axes, hover on every mark, one y-axis. */
export function Chart({ data, layout = {}, height = 260 }: { data: Data[]; layout?: Partial<Layout>; height?: number }) {
  const base: Partial<Layout> = {
    height,
    margin: { l: 48, r: 12, t: 8, b: 36 },
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: 'Inter, Segoe UI, system-ui, sans-serif', size: 12, color: '#15212b' },
    hovermode: 'x unified',
    hoverlabel: { bgcolor: '#fff', bordercolor: '#cfd6dd', font: { size: 12, color: '#15212b' } },
    legend: { orientation: 'h', y: 1.12, x: 0, font: { size: 11 } },
    bargap: 0.25,
    ...layout,
    xaxis: { ...AXIS, ...(layout.xaxis ?? {}) },
    yaxis: { ...AXIS, rangemode: 'tozero', ...(layout.yaxis ?? {}) },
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
