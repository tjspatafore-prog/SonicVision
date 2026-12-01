import { Check, Loader2, AlertCircle, Play } from "lucide-react";

const STEPS = [
  { key: "transcribing", label: "Transcribing lyrics & writing visual prompts" },
  { key: "generating_images", label: "Painting scene artwork" },
  { key: "rendering", label: "Rendering MP4 natively via FFmpeg" },
];

function stepState(currentStatus, key) {
  const order = ["created", "transcribing", "generating_images", "rendering", "completed"];
  const ci = order.indexOf(currentStatus);
  const ki = order.indexOf(key);
  if (currentStatus === "failed") return "failed";
  if (currentStatus === "completed") return "done";
  if (ci > ki) return "done";
  if (ci === ki) return "active";
  return "pending";
}

export default function ProcessingStepper({
  status,
  progress,
  error,
  warning = null,
  scenes = [],
  paused = false,
  onResume = null,
}) {
  const totalScenes = scenes.length;
  const completedScenes = scenes.filter((s) => s.image_status === "completed").length;
  const failedScenes = scenes.filter((s) => s.image_status === "failed").length;
  const doneScenes = completedScenes + failedScenes;
  const displayMsg = error || warning;

  return (
    <div
      data-testid="processing-stepper"
      className="border border-zinc-800 bg-[#141414] rounded-md p-6"
    >
      <div className="flex items-center justify-between mb-4">
        <span className={`label-tracking ${paused ? "text-rose-400" : "text-amber-500"}`}>
          {paused ? "Paused" : "In progress"}
        </span>
        <div className="flex items-center gap-3">
          {paused && onResume && (
            <button
              type="button"
              onClick={onResume}
              data-testid="resume-pipeline-btn"
              className="inline-flex items-center gap-1.5 px-3 py-1 rounded bg-amber-500 hover:bg-amber-400 text-black font-medium text-xs transition-colors"
            >
              <Play className="w-3 h-3" /> Resume
            </button>
          )}
          <span className="text-xs text-zinc-500 tabular-nums">{progress}%</span>
        </div>
      </div>
      <div className="w-full h-1 bg-zinc-900 rounded overflow-hidden mb-6">
        <div
          className="h-full bg-amber-500 transition-all duration-500"
          style={{ width: `${progress}%` }}
        />
      </div>
      <ul className="space-y-3">
        {STEPS.map((s) => {
          const st = stepState(status, s.key);
          const extra =
            s.key === "generating_images" && st === "active" && totalScenes > 0
              ? ` (${doneScenes}/${totalScenes} scenes${failedScenes > 0 ? `, ${failedScenes} failed` : ""})`
              : "";
          return (
            <li key={s.key} className="flex items-center gap-3">
              <span className="w-6 h-6 rounded-full border border-zinc-800 flex items-center justify-center">
                {st === "done" && <Check className="w-3 h-3 text-emerald-500" />}
                {st === "active" &&
                  (paused ? (
                    <AlertCircle className="w-3 h-3 text-rose-400" />
                  ) : (
                    <Loader2 className="w-3 h-3 text-amber-500 animate-spin" />
                  ))}
                {st === "failed" && <AlertCircle className="w-3 h-3 text-rose-500" />}
                {st === "pending" && <span className="w-1.5 h-1.5 rounded-full bg-zinc-700" />}
              </span>
              <span
                className={`text-sm ${
                  st === "active"
                    ? paused
                      ? "text-rose-300"
                      : "text-amber-400"
                    : st === "done"
                    ? "text-zinc-300"
                    : st === "failed"
                    ? "text-rose-400"
                    : "text-zinc-500"
                }`}
              >
                {s.label}
                {extra && <span className="font-mono text-xs text-zinc-400">{extra}</span>}
              </span>
            </li>
          );
        })}
      </ul>
      {displayMsg && (
        <div
          className={`mt-4 p-3 rounded text-xs ${
            error
              ? "border border-rose-900 bg-rose-950/30 text-rose-400"
              : "border border-amber-900/60 bg-amber-950/20 text-amber-300"
          }`}
          data-testid="error-msg"
        >
          {displayMsg}
        </div>
      )}
    </div>
  );
}
