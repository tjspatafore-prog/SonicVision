import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RegionsPlugin from "wavesurfer.js/dist/plugins/regions.esm.js";
import { Play, Pause } from "lucide-react";

const Waveform = forwardRef(function Waveform(
  { audioUrl, scenes, onSceneJump, onSceneStartChange, onTimeUpdate, onPlayStart },
  ref,
) {
  const containerRef = useRef(null);
  const wsRef = useRef(null);
  const regionsRef = useRef(null);
  const onTimeUpdateRef = useRef(onTimeUpdate);
  const onPlayStartRef = useRef(onPlayStart);
  onTimeUpdateRef.current = onTimeUpdate;
  onPlayStartRef.current = onPlayStart;

  const [ready, setReady] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [totalTime, setTotalTime] = useState(0);

  useImperativeHandle(ref, () => ({
    seekTo(sec) {
      if (wsRef.current && ready) {
        wsRef.current.setTime(Math.max(0, sec));
        setCurrentTime(sec);
      }
    },
    pause() {
      if (wsRef.current && wsRef.current.isPlaying()) {
        wsRef.current.pause();
      }
    },
  }), [ready]);

  useEffect(() => {
    if (!containerRef.current) return;
    const regions = RegionsPlugin.create();
    const ws = WaveSurfer.create({
      container: containerRef.current,
      waveColor: "rgba(255, 255, 255, 0.16)",
      progressColor: "#F59E0B",
      cursorColor: "#F59E0B",
      cursorWidth: 2,
      height: 56,
      barWidth: 2,
      barGap: 2,
      barRadius: 1,
      normalize: true,
      url: audioUrl,
      plugins: [regions],
    });
    wsRef.current = ws;
    regionsRef.current = regions;

    ws.on("ready", () => {
      setReady(true);
      setTotalTime(ws.getDuration());
    });
    ws.on("audioprocess", () => {
      const t = ws.getCurrentTime();
      setCurrentTime(t);
      onTimeUpdateRef.current?.(t);
    });
    ws.on("seeking", () => {
      const t = ws.getCurrentTime();
      setCurrentTime(t);
      onTimeUpdateRef.current?.(t);
    });
    ws.on("play", () => {
      setPlaying(true);
      onPlayStartRef.current?.();
    });
    ws.on("pause", () => setPlaying(false));
    ws.on("finish", () => setPlaying(false));

    return () => {
      try {
        ws.destroy();
      } catch (err) {
        if (typeof console !== "undefined" && console.debug) {
          console.debug("[Waveform] destroy ignored:", err?.message);
        }
      }
    };
  }, [audioUrl]);

  const scenesKey = useMemo(
    () =>
      scenes.map((s) => `${s.idx}:${s.start.toFixed(3)}:${s.end.toFixed(3)}`).join("|"),
    [scenes],
  );

  useEffect(() => {
    const regions = regionsRef.current;
    if (!regions || !ready) return;
    regions.clearRegions();
    scenes.forEach((s, i) => {
      const r = regions.addRegion({
        id: `scene-${s.idx}`,
        start: s.start,
        end: s.end,
        drag: false,
        resize: true,
        color: i % 2 === 0 ? "rgba(245, 158, 11, 0.10)" : "rgba(245, 158, 11, 0.05)",
        content: `#${i + 1}`,
      });
      r.on("click", () => {
        wsRef.current?.setTime(s.start);
        onTimeUpdateRef.current?.(s.start);
        onSceneJump?.(i, s.start);
      });
      r.on("update-end", () => {
        const newStart = r.start;
        if (Math.abs(newStart - s.start) > 0.02) {
          onSceneStartChange?.(i, newStart);
        }
      });
    });
  }, [scenesKey, ready, scenes, onSceneJump, onSceneStartChange]);

  const togglePlay = () => {
    if (!wsRef.current) return;
    if (playing) wsRef.current.pause();
    else wsRef.current.play();
  };

  const fmt = (s) => {
    if (!isFinite(s)) return "0:00";
    const m = Math.floor(s / 60);
    const r = Math.floor(s % 60);
    return `${m}:${r.toString().padStart(2, "0")}`;
  };

  return (
    <div
      data-testid="waveform-box"
      className="border border-zinc-800 bg-[#141414] rounded-md p-4"
    >
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={togglePlay}
            disabled={!ready}
            data-testid="waveform-play-btn"
            className="w-8 h-8 rounded-full bg-amber-500 hover:bg-amber-400 text-black flex items-center justify-center disabled:opacity-40 transition-colors"
            title={playing ? "Pause audio" : "Play audio"}
          >
            {playing ? <Pause className="w-4 h-4" /> : <Play className="w-4 h-4 ml-0.5" />}
          </button>
          <div>
            <span className="label-tracking block">Audio waveform</span>
            <span className="text-[11px] text-zinc-500">
              Click a region to jump · drag a boundary to nudge timing
            </span>
          </div>
        </div>
        <span className="text-xs text-zinc-400 font-mono tabular-nums">
          {fmt(currentTime)} / {fmt(totalTime)}
        </span>
      </div>
      <div ref={containerRef} className="w-full" />
    </div>
  );
});

export default Waveform;
