import type { HourlyForecast } from '../types/api';

interface Props {
  data: HourlyForecast[];
}

export function ForecastChart({ data }: Props) {
  const width = 660;
  const height = 220;
  const pad = { top: 18, right: 18, bottom: 34, left: 42 };
  const plotWidth = width - pad.left - pad.right;
  const plotHeight = height - pad.top - pad.bottom;
  const max = Math.max(150, ...data.map((point) => point.pm25_q90 + 10));
  const x = (index: number) => pad.left + (index / Math.max(data.length - 1, 1)) * plotWidth;
  const y = (value: number) => pad.top + plotHeight - (value / max) * plotHeight;
  const line = data.map((point, index) => `${index === 0 ? 'M' : 'L'} ${x(index)} ${y(point.pm25_q50)}`).join(' ');
  const upper = data.map((point, index) => `${x(index)},${y(point.pm25_q90)}`).join(' ');
  const lower = [...data].reverse().map((point, reverseIndex) => {
    const index = data.length - 1 - reverseIndex;
    return `${x(index)},${y(point.pm25_q10)}`;
  }).join(' ');

  const ticks = [0, 50, 100, 150];
  const label = (timestamp: string) => new Date(timestamp).toLocaleTimeString('en-IN', { hour: 'numeric', hour12: true });

  return (
    <div className="chart-wrap">
      <div className="chart-legend">
        <span><i className="legend-dot median" /> Median estimate</span>
        <span><i className="legend-dot range" /> Q10–Q90 range</span>
      </div>
      <svg className="forecast-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Illustrative PM2.5 forecast with uncertainty range">
        {ticks.map((tick) => (
          <g key={tick}>
            <line x1={pad.left} x2={width - pad.right} y1={y(tick)} y2={y(tick)} className="chart-grid" />
            <text x={pad.left - 10} y={y(tick) + 4} className="chart-axis" textAnchor="end">{tick}</text>
          </g>
        ))}
        <polygon points={`${upper} ${lower}`} className="chart-band" />
        <path d={line} className="chart-line" />
        {data.map((point, index) => (
          <circle key={point.timestamp} cx={x(index)} cy={y(point.pm25_q50)} r="4" className="chart-point">
            <title>{`${label(point.timestamp)} · Q50 ${point.pm25_q50} µg/m³`}</title>
          </circle>
        ))}
        {data.map((point, index) => (
          <text key={point.timestamp} x={x(index)} y={height - 9} className="chart-axis" textAnchor="middle">{label(point.timestamp)}</text>
        ))}
      </svg>
      <p className="chart-note">Concentration in µg/m³ · demo data until the live API is connected</p>
    </div>
  );
}
