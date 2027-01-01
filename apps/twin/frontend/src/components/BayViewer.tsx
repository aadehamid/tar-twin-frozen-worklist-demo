import { ZOOM_IN, ZOOM_OUT } from "./mapZoom";
import { useEffect, useMemo, useRef, useState } from "react";
import { apiFetch, apiResponse } from "../api";
import { useRead } from "../decisionData";
import { Loading, type DecisionProps } from "./decisionParts";
import type { BayControls } from "./BayScene";
import type { ScheduleSimopsResponse } from "../types";
import "./bay.css";

type Study = {
  id: string; baseline_id: string; shift_review_id: string; published_at_utc: string;
  assets: { tag: string }[]; elevation: string;
};

export default function BayViewer(props: DecisionProps) {
  const { location: loc, navigate, reads } = props;
  const schedule = reads.schedule.data;
  // Only the server knows whether this role received the matching supplement.
  const allowed = schedule?.schedule_available && schedule.shift_reviews.length > 0;
  const query = "?" + new URLSearchParams({ exercise_id: loc.exercise, as_of_month: loc.month });
  const study = useRead(allowed ? query : null, (signal) =>
    apiFetch<Study>("/api/v1/schedule/bay/study" + query, { signal }));
  const issue = study.data;
  const matched = issue && schedule && schedule.baseline_id === issue.baseline_id
    && schedule.shift_reviews.some((row) => row.record_id === issue.shift_review_id && row.published_at_utc === issue.published_at_utc)
    && issue.assets.some((row) => row.tag === loc.tag);

  return <section className="map-frame exchanger-bay" aria-label="Exchanger bay">
    <div className="map-head">
      <button type="button" className="btn-subtle" onClick={() => navigate({ bay: false })}>Plot plan</button>
      <strong>Exchanger bay</strong>
      <button type="button" className="bare" onClick={() => navigate({ panel: "shift" })}>Shift {loc.shift}</button>
    </div>
    {!schedule ? <Loading name="the shift plan" read={reads.schedule} />
      : !allowed ? <p>No bay illustration is issued for this schedule. Use the plot plan.</p>
      : !issue ? <Loading name="the bay illustration" read={study} />
      : !matched ? <p>Check the equipment and schedule revision before using this illustration.</p>
      : <Illustration study={issue} schedule={schedule} query={query} tag={loc.tag} shift={loc.shift} onPick={props.onSelectTag} />}
  </section>;
}

type FigureProps = {
  study: Study; schedule: ScheduleSimopsResponse; query: string;
  tag: string; shift: number; onPick: (tag: string) => void;
};

function Illustration({ study, schedule, query, tag, shift, onPick }: FigureProps) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const control = useRef<BayControls | null>(null);
  const pick = useRef(onPick);
  pick.current = onPick;
  const [state, setState] = useState<"loading" | "ready" | "unavailable">("loading");
  const [front, setFront] = useState(false);
  const elevation = front || state !== "ready";
  const activities = useMemo(() => schedule.activities.filter((activity) =>
    activity.scheduled_shifts.includes(shift)), [schedule, shift]);
  const active = useMemo(() => new Set(activities.flatMap((row) => row.equipment_tags)), [activities]);

  useEffect(() => {
    const target = canvas.current!;
    const abort = new AbortController();
    const { signal } = abort;
    const lost = () => { if (!signal.aborted) setState("unavailable"); };
    target.addEventListener("webglcontextlost", lost);
    async function load() {
      const context = target.getContext("webgl2", { alpha: true, antialias: true });
      if (!context) { lost(); return; }
      const [renderer, raw] = await Promise.all([
        import("./BayScene"),
        apiResponse("/api/v1/schedule/bay/model" + query, { signal }).then((r) => r.arrayBuffer()),
      ]);
      if (signal.aborted) return;
      const viewer = await renderer.createBay(target, context, raw, study.assets.map((a) => a.tag),
        (next) => pick.current(next), signal);
      if (signal.aborted) { viewer?.dispose(); return; }
      control.current = viewer;
      if (viewer && !context.isContextLost()) setState("ready");
      else lost();
    }
    load().catch(lost);
    return () => {
      abort.abort();
      target.removeEventListener("webglcontextlost", lost);
      control.current?.dispose();
      control.current = null;
    };
  }, [query, study]);

  useEffect(() => { control.current?.update(tag, active); }, [tag, active, state]);

  const source = useMemo(() => new DOMParser().parseFromString(study.elevation, "image/svg+xml"), [study]);
  const drawing = useMemo(() => {
    if (!elevation) return;
    // Keep the approved front elevation isolated in an image. Never insert raw SVG into the page.
    const svg = source.cloneNode(true) as Document;
    for (const asset of study.assets) {
      const color = asset.tag === tag ? "#52ccff" : active.has(asset.tag) ? "#ffb750" : "#c3d3dc";
      svg.getElementById(asset.tag)?.setAttribute("color", color);
    }
    return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(svg));
  }, [elevation, source, study, tag, active]);

  return <>
    <div className="bay-stage">
      <canvas ref={canvas} tabIndex={0} hidden={elevation} aria-label="PPC exchanger model"
        aria-description="Use the arrow keys to rotate, plus and minus to zoom, and Home to reset. Choose a shell below." />
      {elevation && <img src={drawing} alt="PPC bay elevation" />}
      <div className="bay-tools">
        <div className="bay-mode">
          <button type="button" disabled={state === "unavailable"} aria-pressed={!elevation}
            onClick={() => setFront(false)}>3D</button>
          <button type="button" aria-pressed={elevation} onClick={() => setFront(true)}>Elevation</button>
        </div>
        {!elevation && <div className="bay-mode">
          <button type="button" className="rotate-step" aria-label="Zoom in" onClick={() => control.current?.zoom(ZOOM_IN)}>+</button>
          <button type="button" className="rotate-step" aria-label="Zoom out" onClick={() => control.current?.zoom(ZOOM_OUT)}>−</button>
          <button type="button" onClick={() => control.current?.reset()}>Reset view</button>
        </div>}
      </div>
      <span className="bay-caption" role="status">{state === "unavailable" ? "3D unavailable · Front elevation"
        : state === "loading" ? "Loading 3D…" : front ? "Front elevation" : "Drag or use arrows to rotate · Select a shell"}</span>
    </div>
    <div className="bay-stations" role="group" aria-label="Planned work this shift">
      {study.assets.map((asset) => {
        const ids = activities.filter((row) => row.equipment_tags.includes(asset.tag)).map((row) => row.activity_id);
        return <button key={asset.tag} type="button" aria-pressed={asset.tag === tag} onClick={() => onPick(asset.tag)}>
          <b>{asset.tag}</b>
          <small className={ids.length ? "attention" : ""}>{ids.join(" · ") || "No linked task"}</small>
        </button>;
      })}
    </div>
    <div className="bay-note"><span>{study.id} · Planning illustration</span><strong>Clearance unknown</strong></div>
  </>;
}
