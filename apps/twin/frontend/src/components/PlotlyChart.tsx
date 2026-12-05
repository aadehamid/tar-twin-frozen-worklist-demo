import { useEffect, useRef } from "react";
import Plotly from "plotly.js-basic-dist-min";

interface PlotlyChartProps {
  data: Array<Record<string, unknown>>;
  layout: Record<string, unknown>;
  ariaLabel: string;
  height?: number;
  theme?: "light" | "dark";
}

export function PlotlyChart({
  data,
  layout,
  ariaLabel,
  height = 290,
  theme = "light",
}: PlotlyChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const isDark = theme === "dark";
    const textColor = isDark ? "#e2e8f0" : "#1e293b";
    const gridColor = isDark ? "rgba(148, 163, 184, 0.18)" : "rgba(15, 23, 42, 0.08)";
    const plotBg = isDark ? "rgba(15, 23, 42, 0.45)" : "#ffffff";

    void Plotly.react(
      el,
      data,
      {
        paper_bgcolor: "transparent",
        plot_bgcolor: plotBg,
        font: {
          family: "Inter, -apple-system, BlinkMacSystemFont, sans-serif",
          size: 12,
          color: textColor,
        },
        margin: { l: 58, r: 22, t: 36, b: 46 },
        xaxis: { gridcolor: gridColor, zerolinecolor: gridColor },
        yaxis: { gridcolor: gridColor, zerolinecolor: gridColor },
        ...layout,
      },
      { displayModeBar: false, responsive: true },
    );

    const observer =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => {
            if (containerRef.current) {
              Plotly.Plots.resize(containerRef.current);
            }
          })
        : null;
    observer?.observe(el);

    return () => {
      observer?.disconnect();
      Plotly.purge(el);
    };
  }, [data, layout, theme]);

  return (
    <div
      ref={containerRef}
      role="img"
      aria-label={ariaLabel}
      style={{ width: "100%", height: `${height}px` }}
    />
  );
}
