import { Area, CartesianGrid, ComposedChart, Line, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { ActivityRequest, Candidate, ForecastPoint, ForecastSeries } from '../types/api';
import { fmt, formatClock, formatDateTime, sourceName } from './Status';

const colors = ['#245843', '#275f8e', '#945b22', '#765593', '#467575'];
type Mark = { value: number | null; range: [number, number] | null; source?: ForecastPoint['source'] };
type Row = { time: number; marks: Record<string, Mark> };

export function forecastRows(series: ForecastSeries[]): Row[] {
  const timeline = new Map<number, Row>();
  for (const venue of series) for (const point of venue.forecasts) {
    const time = Date.parse(point.valid_at);
    if (!Number.isFinite(time)) continue;
    const row = timeline.get(time) ?? { time, marks: {} };
    row.marks[venue.location_id] = {
      value: point.pm25 ?? null, source: point.source,
      range: point.source === 'local_ml_estimate' && point.lower_bound != null && point.upper_bound != null
        ? [point.lower_bound, point.upper_bound] : null,
    };
    timeline.set(time, row);
  }
  const rows = [...timeline.values()].sort((a,b) => a.time - b.time);
  for (let index = rows.length - 1; index > 0; index--) {
    const step = 3_600_000;
    for (let missing = rows[index].time - step; missing > rows[index - 1].time; missing -= step) {
      rows.splice(index, 0, { time: missing, marks: {} });
    }
  }
  return rows;
}

interface Props { series: ForecastSeries[]; active?: Candidate | null; request?: ActivityRequest }
export function ForecastChart({ series, active, request }: Props) {
  const rows = forecastRows(series);
  if (!rows.some(row => Object.values(row.marks).some(mark => mark.value !== null))) {
    return <p className="data-empty">No hourly PM2.5 values were available for this range.</p>;
  }
  const original = request?.original_plan;
  const originalStart = original ? Date.parse(original.start_time) : null;
  const originalEnd = originalStart != null && request ? originalStart + request.duration_minutes * 60_000 : null;
  return <div>
    <div className="chart-legend">{series.map((venue, index) => <span key={venue.location_id}>
      <i style={{ background: colors[index % colors.length] }}/>{venue.location_name || venue.location_id}
    </span>)}</div>
    <div className="chart-frame" aria-label="Hourly forecast chart">
      <ResponsiveContainer width="100%" height={300}>
        <ComposedChart data={rows} margin={{ top: 12, right: 12, left: 0, bottom: 2 }}>
          <CartesianGrid stroke="#e4ebe4" vertical={false}/>
          <XAxis dataKey="time" type="number" domain={['dataMin','dataMax']} tickFormatter={formatClock}
            ticks={rows.map(row => row.time)} minTickGap={26} tick={{ fontSize: 11 }}/>
          <YAxis domain={[0, 'auto']} width={48} tick={{ fontSize: 11 }}/>
          <Tooltip filterNull={false} content={({ active: show, label }) => {
            if (!show) return null;
            const row = rows.find(item => item.time === Number(label));
            if (!row) return null;
            return <div className="chart-tooltip"><b>{formatDateTime(new Date(row.time).toISOString())}</b>
              {series.map(venue => {
                const mark = row.marks[venue.location_id];
                return <div key={venue.location_id}>{venue.location_name || venue.location_id} · {fmt(mark?.value, ' µg/m³')}
                  <small>{sourceName(mark?.source)}{mark?.range ? ` · ${fmt(mark.range[0])}–${fmt(mark.range[1])}` : ''}</small>
                </div>;
              })}
            </div>;
          }}/>
          {active && <ReferenceArea x1={Date.parse(active.start_time)} x2={Date.parse(active.end_time)} fill="#b2cfac" fillOpacity={0.27}/>}
          {originalStart != null && originalEnd != null && <ReferenceArea x1={originalStart} x2={originalEnd}
            stroke="#84632f" strokeDasharray="5 4" fillOpacity={0}/>}
          {series.map((venue, i) => <Area key={`range-${venue.location_id}`}
            dataKey={(row: Row) => row.marks[venue.location_id]?.range ?? null}
            stroke="none" fill={colors[i % colors.length]} fillOpacity={0.13} connectNulls={false} isAnimationActive={false}/>)}
          {series.map((venue, i) => <Line key={venue.location_id} type="linear"
            dataKey={(row: Row) => row.marks[venue.location_id]?.value ?? null} stroke={colors[i % colors.length]}
            strokeWidth={2} connectNulls={false} isAnimationActive={false} dot={props => {
              const mark = (props.payload as Row | undefined)?.marks[venue.location_id];
              if (!mark || mark.value === null || props.cx == null || props.cy == null) return <g/>;
              return mark.source === 'regional_api_fallback'
                ? <rect x={props.cx-3} y={props.cy-3} width={6} height={6} fill={colors[i % colors.length]}/>
                : <circle cx={props.cx} cy={props.cy} r={3} fill={colors[i % colors.length]}/>;
            }}/>)}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
    <p className="chart-note">IST · PM2.5 in µg/m³. Circles show local ML and squares show regional values. Shading marks the selected window and available local bounds.{original ? ' The dashed outline marks the original plan.' : ''}</p>
    <details className="phase6-disclosure"><summary>Hourly forecast values</summary>
      <div className="table-scroll"><table><thead><tr><th>Hour (IST)</th>{series.map(row => <th key={row.location_id}>{row.location_name || row.location_id}</th>)}</tr></thead>
        <tbody>{rows.map(row => <tr key={row.time}><th scope="row">{formatClock(row.time)}</th>{series.map(venue => {
          const mark = row.marks[venue.location_id]; return <td key={venue.location_id}>{fmt(mark?.value)}<small>{sourceName(mark?.source)}</small></td>;
        })}</tr>)}</tbody></table></div>
    </details>
  </div>;
}
