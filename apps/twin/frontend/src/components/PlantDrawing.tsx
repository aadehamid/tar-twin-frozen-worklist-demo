import type { PlotEquipmentItem, PlotPlanData } from "../types";

// Equipment symbols preserve PPC plot centres. They illustrate class and status,
// never a measured footprint, a pipe connection or a safe operating boundary.
const DX = 10;
const DY = 7;

function SymbolFor({ kind }: { kind: string }) {
  switch (kind) {
    case "exchanger":
      return <>
        <rect x="-27" y="-10" width="54" height="20" rx="9" />
        <path d="M-17 -12v24m3 -24v24M14 -12v24m3 -24v24M-13 -5h26M-13 0h26M-13 5h26M-8 -10v-6h-4m20 26v6h4M-31 0h4m54 0h4" />
      </>;
    case "column":
    case "vessel":
    case "filter":
      return <>
        <rect x="-12" y="-17" width="24" height="34" rx="11" />
        <path d="M-12 -8h24M-12 8h24M0 -17v-4M0 17v3M12 -4h6m-30 8h-6" />
        {kind === "filter" ? <path d="m-10 -8 20 16M-10 8 10 -8" />
          : kind === "column" ? <path d="M-10 -3H6M-6 3h16" /> : <path d="M-7 -5v9" opacity=".5" />}
      </>;
    case "pump":
      return <>
        <circle r="12" /><circle r="4" />
        <path d="M-5 -11v-5h20v6H6M-12 0h-7M-8 9l-5 7h26L8 9" />
      </>;
    case "reactor":
      return <>
        <circle r="20" /><circle r="15" /><circle r="6" />
        <path d="M-6 -20v-5h12v5M6 20v4H-6v-4M-20 -5h-5v10h5m40 -10h5V5h-5" />
      </>;
    case "heater":
      return <>
        <rect x="-34" y="-30" width="68" height="60" rx="2" />
        <path d="M-27 -24h54v48h-54ZM-22 -16h36q10 0 10 5t-10 5h-28q-10 0-10 6t10 6h28q10 0 10 5t-10 5h-36" />
        <path d="M-34 -17h-6m6 34h-6M34 -17h6m-6 34h6" />
      </>;
    case "air_cooler":
      return <>
        <rect x="-37" y="-17" width="74" height="34" rx="2" />
        {[-18,18].map((x) => <g key={x} transform={`translate(${x},0)`}>
          <circle r="13" /><circle r="3" /><path d="M-8 -10 0 -3 8 -10M-8 10 0 3 8 10M-10 -8 -3 0 -10 8M10 -8 3 0 10 8" />
        </g>)}
      </>;
    case "turbine":
    case "compressor":
      return <g transform={kind === "turbine" ? "rotate(180)" : undefined}>
        <path d="M-19 -16 13 -9V9L-19 16ZM-19 -7h-6V7h6M13 -4h12V4H13M-12 -13v26M-6 -12v24M0 -11v22M6 -9v18" />
      </g>;
    default: return <rect x="-14" y="-12" width="28" height="24" />;
  }
}

export function plotFrame(plan: PlotPlanData, area?: string) {
  const a = plan.areas.find((row) => area === row.code);
  return a ? [a.x_min_m * DX - 6, a.y_min_m * DY - 6,
    (a.x_max_m - a.x_min_m) * DX + 12, (a.y_max_m - a.y_min_m) * DY + 12].join(" ")
    : `0 0 ${plan.width_m * DX} ${plan.height_m * DY}`;
}

export function PlantLayout({ plan, reviewAreas, focus }: {
  plan: PlotPlanData; reviewAreas: string[]; focus?: string;
}) {
  const [start, end] = plan.pipe_rack_y_range_m;
  const width = plan.width_m * DX;
  const rack = (start + end) * DY / 2;
  return <g aria-hidden="true" pointerEvents="none">
    <defs>
      <pattern id="plot-grid" width={DX * 5} height={DY * 5} patternUnits="userSpaceOnUse">
        <path d={`M0 ${DY * 5}V0H${DX * 5}`} fill="none" stroke="#304052" strokeWidth="1" />
        <circle r="1.6" fill="#65819a" />
      </pattern>
      <pattern id="review-hatch" patternUnits="userSpaceOnUse" width="16" height="16">
        <path d="M-8 8 8 -8M0 16 16 0M8 24 24 8" stroke="#f8b343" opacity=".17" />
      </pattern>
      <pattern id="rack-bays" patternUnits="userSpaceOnUse" width="48" height="28">
        <path d="M0 1H48M0 27H48M1 1v26l46 -26v26" stroke="#546778" fill="none" />
        <path d="M0 9H48M0 17H48" stroke="#415566" fill="none" />
      </pattern>
    </defs>
    <rect width={width} height={plan.height_m * DY} fill="url(#plot-grid)" opacity=".68" />
    {plan.areas.filter((a) => !focus || a.code === focus).map((a) => {
      const active = reviewAreas.includes(a.code);
      const x = a.x_min_m * DX, y = a.y_min_m * DY;
      const w = (a.x_max_m - a.x_min_m) * DX, h = (a.y_max_m - a.y_min_m) * DY;
      return <g key={a.code} transform={`translate(${x} ${y})`}>
        <rect width={w} height={h} rx="4" fill={active ? "url(#review-hatch)" : "#1d2a36"} fillOpacity={active ? 1 : .66}
          stroke={active ? "#ecaf58" : "#425261"} strokeWidth="1.6" />
        <text x="12" y="23" fontSize="17" fontWeight="600" fill={active ? "#ffbf64" : "#c8d6e4"}>
          <tspan fontFamily="var(--font-mono)" fontSize="14" fill={active ? "#ffbf64" : "#92a7bc"}>{a.code}</tspan>
          <tspan dx="9">{a.name}</tspan>
        </text>
      </g>;
    })}
    <svg x={2 * DX} y={rack - 14} width={width - 4 * DX} height="28">
      <rect width="100%" height="28" fill="url(#rack-bays)" />
    </svg>
    <rect x={width / 2 - 92} y={rack - 15} width="184" height="30" fill="#151e27" />
    <text x={width / 2} y={rack + 5} textAnchor="middle" fontFamily="var(--font-mono)" fontSize="14"
      letterSpacing="2" fill="#9caec0">MAIN PIPE RACK</text>
  </g>;
}

export function EquipmentMark({ asset, kind, selected, highlighted, color, count, onPick }: {
  asset: PlotEquipmentItem; kind: string; selected: boolean; highlighted: boolean;
  color: string; count?: number; onPick: () => void;
}) {
  const height = kind === "heater" ? 45 : kind === "reactor" ? 40 : 33;
  const width = kind === "air_cooler" || kind === "heater" ? 90 : kind === "pump" ? 59 : 78;
  const stroke = selected ? "#fff" : color;
  return <g transform={`translate(${asset.x_m * DX} ${asset.y_m * DY})`} data-tag={asset.tag}
    className="asset-mark" role="button" aria-pressed={selected} tabIndex={0}
    aria-label={`Equipment ${asset.tag}${count == null ? "" : `, ${count} linked or proposed jobs`}`}
    onClick={onPick} onKeyDown={(e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onPick(); }
    }}>
    <title>{asset.tag} · {kind.replaceAll("_", " ")} · {asset.area} · {asset.x_m} m, {asset.y_m} m</title>
    <rect className="mark-target" x={-width/2} y={-height+4} width={width} height={height*2+3} rx="6"
      fill={selected ? "#125276" : "#273c4c"} fillOpacity={selected ? 1 : highlighted ? .9 : 0}
      stroke={selected ? "#83d7ff" : highlighted ? color : "none"} strokeWidth="2.25" />
    <g stroke={stroke} fill={color} fillOpacity=".17" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round">
      <SymbolFor kind={kind} />
    </g>
    <text y={height} textAnchor="middle" fill="#f0f5fc" fontSize={kind === "pump" ? 13 : 15}
      fontFamily="var(--font-mono)" fontWeight="600">{asset.tag}</text>{" "}
    {Boolean(count) && <g transform={`translate(${width/2-6} ${10-height})`}>
      <circle r="10" fill="#111b25" stroke={stroke} />
      <text y="4.6" textAnchor="middle" fontSize="13" fill={stroke} fontWeight="600">{count}</text>
    </g>}
  </g>;
}
