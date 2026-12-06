import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useNavigate } from "react-router-dom";
import {
  getProject,
  getHealth,
  fileUrl,
  projectFileUrl,
  audioUrl,
  regenerateScene,
  updateOverlay,
  triggerRender,
  triggerTeaser,
  updateScene,
  cancelProject,
  setBurnSubtitles,
  downloadSrtUrl,
  downloadVideoUrl,
  previewVideoUrl,
  teaserUrl,
  runStepTranscribe,
  runStepGenerateImages,
  runStepRender,
  retryFailedScenes,
} from "@/lib/api";
import { presetByKey } from "@/lib/stylePresets";
import ProcessingStepper from "@/components/ProcessingStepper";
import TimelineScene from "@/components/TimelineScene";
import OverlayControls from "@/components/OverlayControls";
import SceneEditDialog from "@/components/SceneEditDialog";
import Waveform from "@/components/Waveform";
import LiveLyricOverlay from "@/components/LiveLyricOverlay";
import { toast } from "sonner";
import {
  Download,
  Subtitles,
  Film,
  RefreshCw,
  Loader2,
  X,
  Ban,
  Share2,
  Sparkles,
  Flame,
  AlertTriangle,
} from "lucide-react";

function getActiveSceneIdx(scenes, t) {
  if (!scenes || scenes.length === 0) return -1;
  for (let i = scenes.length - 1; i >= 0; i--) {
    if (t >= scenes[i].start) return i;
  }
  return 0;
}

export default function Editor() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [project, setProject] = useState(null);
  const [loading, setLoading] = useState(true);
  const [overlayDraft, setOverlayDraft] = useState(null);
  const [savingOverlay, setSavingOverlay] = useState(false);
  const [rerendering, setRerendering] = useState(false);
  const [previewTime, setPreviewTime] = useState(0);
  const [editingScene, setEditingScene] = useState(null);
  const [baking, setBaking] = useState(false);
  const [pipelineError, setPipelineError] = useState(null);
  const [pipelinePaused, setPipelinePaused] = useState(false);
  const [ephemeralStorage, setEphemeralStorage] = useState(false);
  const [dismissedStorageNote, setDismissedStorageNote] = useState(false);

  const videoRef = useRef(null);
  const waveformRef = useRef(null);
  const overlaySaveTimer = useRef(null);
  const pipelineRunningRef = useRef(false);
  const cancelledRef = useRef(false);
  const ephemeralRef = useRef(false);

  const fetchProject = useCallback(async () => {
    try {
      const p = await getProject(id);
      setProject(p);
      setOverlayDraft((prev) => prev || p.overlay_style);
      return p;
    } catch {
      toast.error("Project not found");
      navigate("/");
      return null;
    } finally {
      setLoading(false);
    }
  }, [id, navigate]);

  useEffect(() => {
    cancelledRef.current = false;
    fetchProject();
    getHealth()
      .then((h) => {
        const eph = Boolean(h?.ephemeral_storage);
        ephemeralRef.current = eph;
        setEphemeralStorage(eph);
      })
      .catch(() => {});
    return () => {
      cancelledRef.current = true;
    };
  }, [id, fetchProject]);

  // Resumable step pipeline driver (Vercel serverless safe — drives created -> transcribe -> batches -> render)
  const drivePipeline = useCallback(
    async (initialProj) => {
      if (!initialProj || pipelineRunningRef.current) return;
      const activeStatuses = ["created", "transcribing", "generating_images", "rendering"];
      if (!activeStatuses.includes(initialProj.status)) return;

      pipelineRunningRef.current = true;
      setPipelineError(null);
      setPipelinePaused(false);
      let cur = initialProj;

      const retryDelays = [700, 1200, 1800, 2500, 3500];
      const runWithRetry = async (fn) => {
        for (let attempt = 0; ; attempt += 1) {
          try {
            const out = await fn();
            if (attempt > 0) setPipelineError(null);
            return out;
          } catch (err) {
            const httpStatus = err?.response?.status;
            const isRetryable = !httpStatus || httpStatus === 404 || httpStatus >= 502;
            if (isRetryable && attempt < retryDelays.length && !cancelledRef.current) {
              setPipelineError(
                `Reconnecting to worker instance… (retry ${attempt + 1}/${retryDelays.length})`,
              );
              await new Promise((r) => setTimeout(r, retryDelays[attempt]));
              continue;
            }
            throw err;
          }
        }
      };

      try {
        if (cur.status === "created" || cur.status === "transcribing") {
          setProject((prev) => (prev ? { ...prev, status: "transcribing", progress: Math.max(prev.progress || 0, 5) } : prev));
          cur = await runWithRetry(() => runStepTranscribe(id));
          if (cancelledRef.current) return;
          setProject(cur);
        }

        while (cur.status === "generating_images" && !cancelledRef.current) {
          const perScene = cur.images_per_scene || 1;
          const batchSize = perScene === 1 ? 4 : perScene === 2 ? 2 : 1;
          const res = await runWithRetry(() => runStepGenerateImages(id, batchSize));
          if (cancelledRef.current) return;
          cur = res.project;
          setProject(cur);
          if (res.last_error) {
            setPipelineError(`Scene image warning: ${res.last_error}`);
          } else if (res.failed === 0) {
            setPipelineError(null);
          }
          if (res.remaining === 0 || cur.status !== "generating_images") break;
        }

        if (cur.status === "rendering" && !cancelledRef.current) {
          cur = await runWithRetry(() => runStepRender(id));
          if (cancelledRef.current) return;
          setProject(cur);
          toast.success("Your music video is ready!");
        }
      } catch (e) {
        if (!cancelledRef.current) {
          const httpStatus = e?.response?.status;
          const msg =
            httpStatus === 404 && ephemeralRef.current
              ? "Project not found on this Vercel instance (temporary storage mode). Connect Vercel Blob in your Vercel Storage tab so projects & artwork persist across all instances, or click Resume to retry."
              : e.response?.data?.detail || e.message || "Pipeline step failed";
          setPipelineError(msg);
          setPipelinePaused(true);
          toast.error(msg);
          getProject(id).then((latest) => setProject(latest)).catch(() => {});
        }
      } finally {
        pipelineRunningRef.current = false;
      }
    },
    [id],
  );

  const handleResumePipeline = useCallback(async () => {
    setPipelineError(null);
    setPipelinePaused(false);
    let latest = project;
    try {
      latest = await getProject(id);
      setProject(latest);
    } catch {
      // fall back to current state
    }
    drivePipeline(latest || project);
  }, [id, project, drivePipeline]);

  useEffect(() => {
    if (!project || pipelinePaused) return;
    if (["created", "transcribing", "generating_images", "rendering"].includes(project.status)) {
      drivePipeline(project);
    }
  }, [project?.status, pipelinePaused, drivePipeline]);

  // 60fps requestAnimationFrame video time sync for smooth Karaoke/Kinetic overlays
  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    let rafId = null;

    const tick = () => {
      if (videoRef.current) {
        setPreviewTime(videoRef.current.currentTime);
        if (!videoRef.current.paused && !videoRef.current.ended) {
          rafId = requestAnimationFrame(tick);
        } else {
          rafId = null;
        }
      }
    };

    const onPlay = () => {
      waveformRef.current?.pause();
      if (!rafId) rafId = requestAnimationFrame(tick);
    };
    const onPauseOrEnd = () => {
      if (rafId) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      if (videoRef.current) setPreviewTime(videoRef.current.currentTime);
    };
    const onTime = () => setPreviewTime(v.currentTime);

    v.addEventListener("play", onPlay);
    v.addEventListener("pause", onPauseOrEnd);
    v.addEventListener("ended", onPauseOrEnd);
    v.addEventListener("timeupdate", onTime);
    v.addEventListener("seeked", onTime);

    return () => {
      if (rafId) cancelAnimationFrame(rafId);
      v.removeEventListener("play", onPlay);
      v.removeEventListener("pause", onPauseOrEnd);
      v.removeEventListener("ended", onPauseOrEnd);
      v.removeEventListener("timeupdate", onTime);
      v.removeEventListener("seeked", onTime);
    };
  }, [project?.render_version, project?.clean_video_filename, project?.video_filename]);

  // Keyboard shortcuts: Space play/pause, ArrowLeft / ArrowRight scene skip
  useEffect(() => {
    const onKeyDown = (e) => {
      const tag = (e.target?.tagName || "").toLowerCase();
      if (["input", "textarea", "select", "button"].includes(tag)) return;
      const v = videoRef.current;
      if (!v || !project?.scenes?.length) return;

      if (e.code === "Space") {
        e.preventDefault();
        if (v.paused) v.play();
        else v.pause();
      } else if (e.code === "ArrowRight" || e.code === "ArrowLeft") {
        e.preventDefault();
        const curIdx = getActiveSceneIdx(project.scenes, v.currentTime);
        const nextIdx =
          e.code === "ArrowRight"
            ? Math.min(project.scenes.length - 1, curIdx + 1)
            : Math.max(0, curIdx - 1);
        const targetTime = project.scenes[nextIdx]?.start ?? 0;
        v.currentTime = targetTime;
        setPreviewTime(targetTime);
        waveformRef.current?.seekTo(targetTime);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [project?.scenes]);

  const activeIdx = useMemo(() => {
    if (!project) return -1;
    return getActiveSceneIdx(project.scenes, previewTime);
  }, [project, previewTime]);

  if (loading || !project || !overlayDraft) {
    return (
      <div className="max-w-[1400px] mx-auto px-6 py-12 text-zinc-400 flex items-center gap-2">
        <Loader2 className="w-4 h-4 animate-spin" /> Loading project...
      </div>
    );
  }

  const isProcessing = ["created", "transcribing", "generating_images", "rendering"].includes(
    project.status,
  );
  const isCompleted = project.status === "completed";
  const hasVideo = Boolean(project.clean_video_filename || project.video_filename);
  const videoSrc = hasVideo
    ? `${previewVideoUrl(project.id)}?v=${project.render_version || 0}`
    : null;
  const isVertical = project.aspect_ratio === "9:16";
  const baseVideoHeight = isVertical ? 1280 : 720;
  const styleMeta = presetByKey(project.style);
  const previewScene = project.scenes[activeIdx];
  const previewImage = previewScene?.image_filename
    ? projectFileUrl(project, previewScene.image_filename)
    : null;
  const failedSceneCount = project.scenes.filter((s) => s.image_status === "failed").length;

  const onOverlayChange = (next) => {
    setOverlayDraft(next);
    if (overlaySaveTimer.current) clearTimeout(overlaySaveTimer.current);
    overlaySaveTimer.current = setTimeout(async () => {
      try {
        setSavingOverlay(true);
        const updated = await updateOverlay(id, next);
        setProject(updated);
      } catch {
        toast.error("Failed to save overlay");
      } finally {
        setSavingOverlay(false);
      }
    }, 450);
  };

  const handleRegenerate = async (sceneIdx, imageIdx = 0) => {
    try {
      const updated = await regenerateScene(id, sceneIdx, imageIdx);
      setProject(updated);
      toast.success(`Scene ${sceneIdx + 1} repainted`);
    } catch (e) {
      toast.error(e.response?.data?.detail || "Regeneration failed");
    }
  };

  const handleReRender = async () => {
    setRerendering(true);
    try {
      toast.message("Rendering video natively with FFmpeg...");
      const updated = await triggerRender(id);
      setProject(updated);
      toast.success("Render complete!");
    } catch (e) {
      toast.error(e.response?.data?.detail || "Render failed");
      fetchProject();
    } finally {
      setRerendering(false);
    }
  };

  const handleRetryFailed = async () => {
    try {
      const updated = await retryFailedScenes(id);
      setProject(updated);
      toast.message(`Retrying ${failedSceneCount} failed scene(s)...`);
    } catch (e) {
      toast.error(e.response?.data?.detail || "Retry failed");
    }
  };

  const handleCancel = async () => {
    if (!window.confirm("Stop this rendering? Partial progress will be kept.")) return;
    try {
      const updated = await cancelProject(id);
      setProject(updated);
      toast.success("Cancelled");
    } catch (e) {
      toast.error(e.response?.data?.detail || "Cancel failed");
    }
  };

  const handleSaveScene = async (body) => {
    try {
      const updated = await updateScene(id, editingScene.idx, body);
      setProject(updated);
      setEditingScene(updated.scenes[editingScene.idx]);
      toast.success("Scene updated");
    } catch (e) {
      toast.error(e.response?.data?.detail || "Update failed");
      throw e;
    }
  };

  const handleDialogRegenerate = async (imageIdx = 0) => {
    if (!editingScene) return;
    try {
      const updated = await regenerateScene(id, editingScene.idx, imageIdx);
      setProject(updated);
      setEditingScene(updated.scenes[editingScene.idx]);
      toast.success("Image repainted");
    } catch {
      toast.error("Regeneration failed");
    }
  };

  const handleToggleBurn = async () => {
    try {
      const updated = await setBurnSubtitles(id, !project.burn_subtitles);
      setProject(updated);
      toast.message(
        updated.burn_subtitles ? "Subtitles will be burned in on next render" : "Subtitles disabled",
      );
    } catch {
      toast.error("Could not update setting");
    }
  };

  const handleBakeAndDownload = async () => {
    if (baking) return;
    setBaking(true);
    try {
      if (overlaySaveTimer.current) {
        clearTimeout(overlaySaveTimer.current);
        overlaySaveTimer.current = null;
        await updateOverlay(id, overlayDraft);
      }
      await setBurnSubtitles(id, true);
      toast.message("Baking lyrics into MP4 with FFmpeg…");
      const finished = await triggerRender(id);
      setProject(finished);

      const a = document.createElement("a");
      a.href = downloadVideoUrl(id);
      a.download = `${finished.name}.mp4`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      toast.success("Done! Your MP4 with baked lyrics is downloading.");
    } catch (e) {
      toast.error(e.response?.data?.detail || e.message || "Bake failed");
    } finally {
      setBaking(false);
    }
  };

  const handleStartTeaser = async () => {
    try {
      toast.message("Cutting loudest 15s into 9:16 + 1:1 teasers...");
      const updated = await triggerTeaser(id);
      setProject(updated);
      toast.success("Teasers ready for download!");
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not build teaser");
      fetchProject();
    }
  };

  const updateSceneStart = async (idx, start) => {
    try {
      const r = await updateScene(id, idx, { start });
      setProject(r);
    } catch (e) {
      toast.error(e.response?.data?.detail || "Invalid timestamp");
    }
  };

  const seekAllPlayers = (sec) => {
    setPreviewTime(sec);
    if (videoRef.current) {
      videoRef.current.currentTime = sec;
    }
    waveformRef.current?.seekTo(sec);
  };

  const scrollToScene = (idx, startSec) => {
    if (typeof startSec === "number") {
      seekAllPlayers(startSec);
    }
    const el = document.querySelector(`[data-testid="timeline-scene-${idx}"]`);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "center" });
      el.classList.add("border-amber-400");
      setTimeout(() => el.classList.remove("border-amber-400"), 1500);
    }
  };

  return (
    <div className="max-w-[1400px] mx-auto px-6 md:px-10 py-8">
      {/* Header */}
      <div className="flex items-start justify-between mb-8 gap-4 flex-wrap">
        <div>
          <span className="label-tracking text-amber-500">Editor</span>
          <h1
            className="text-3xl sm:text-4xl font-light tracking-tight mt-1"
            style={{ fontFamily: "Outfit" }}
            data-testid="project-title"
          >
            {project.name}
          </h1>
          <div className="flex items-center gap-2 mt-2 flex-wrap">
            <span className="text-xs text-zinc-400 font-mono">
              {project.scenes.length} scenes · {project.aspect_ratio} ·{" "}
              {project.resolution || "720p"} · {styleMeta.label}
            </span>
            {project.image_provider && (
              <span className="text-[10px] uppercase font-mono px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-400">
                AI: {project.image_provider}
              </span>
            )}
            {project.timing_engine && (
              <span className="text-[10px] uppercase font-mono px-2 py-0.5 rounded bg-zinc-800 border border-zinc-700 text-zinc-300">
                Timing: {project.timing_engine}
              </span>
            )}
          </div>
          {project.visual_concept && (
            <p className="text-xs text-zinc-500 mt-2 max-w-xl italic line-clamp-2">
              &ldquo;{project.visual_concept}&rdquo;
            </p>
          )}
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {failedSceneCount > 0 && !isProcessing && (
            <button
              type="button"
              onClick={handleRetryFailed}
              data-testid="retry-failed-btn"
              className="inline-flex items-center gap-2 px-3 py-2 rounded border border-amber-500/40 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 text-xs transition-colors"
            >
              <AlertTriangle className="w-3.5 h-3.5" /> Retry {failedSceneCount} failed scene(s)
            </button>
          )}
          {isCompleted && (
            <>
              <a
                href={downloadSrtUrl(project.id)}
                download={`${project.name}.srt`}
                data-testid="download-srt-btn"
                className="inline-flex items-center gap-2 px-4 py-2 rounded border border-zinc-800 hover:border-zinc-700 text-sm text-zinc-300 transition-colors"
              >
                <Subtitles className="w-4 h-4" /> SRT
              </a>
              <a
                href={downloadVideoUrl(project.id)}
                download={`${project.name}.mp4`}
                data-testid="download-video-btn"
                className="inline-flex items-center gap-2 px-4 py-2 rounded bg-amber-500 hover:bg-amber-400 text-black font-medium text-sm transition-colors"
              >
                <Download className="w-4 h-4" /> MP4
              </a>
              <button
                type="button"
                onClick={handleReRender}
                disabled={rerendering}
                data-testid="rerender-btn"
                className="inline-flex items-center gap-2 px-4 py-2 rounded border border-amber-500/40 text-amber-400 hover:bg-amber-500/10 text-sm transition-colors disabled:opacity-40"
              >
                {rerendering ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <RefreshCw className="w-4 h-4" />
                )}
                Re-render
              </button>
            </>
          )}
          {isProcessing && (
            <button
              type="button"
              onClick={handleCancel}
              data-testid="cancel-btn"
              className="inline-flex items-center gap-2 px-4 py-2 rounded border border-rose-500/40 text-rose-300 hover:bg-rose-500/10 text-sm transition-colors"
            >
              <X className="w-4 h-4" /> Cancel
            </button>
          )}
          {(project.status === "cancelled" || project.status === "failed") &&
            project.scenes.some((s) => s.image_filename) && (
              <button
                type="button"
                onClick={handleReRender}
                disabled={rerendering}
                data-testid="rerender-after-cancel-btn"
                className="inline-flex items-center gap-2 px-4 py-2 rounded bg-amber-500 hover:bg-amber-400 text-black font-medium text-sm disabled:opacity-40 transition-colors"
              >
                {rerendering ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <RefreshCw className="w-4 h-4" />
                )}
                Retry render
              </button>
            )}
        </div>
      </div>

      {isProcessing && ephemeralStorage && !dismissedStorageNote && (
        <div
          className="mb-4 px-4 py-2.5 border border-amber-800/60 bg-amber-950/25 rounded text-amber-200 text-xs flex items-center justify-between gap-3"
          data-testid="ephemeral-storage-banner"
        >
          <span>
            Running in temporary Vercel instance storage. Connect <strong>Vercel Blob</strong> in your Vercel project Storage tab so scenes &amp; artwork persist seamlessly across all serverless workers.
          </span>
          <button
            type="button"
            onClick={() => setDismissedStorageNote(true)}
            className="shrink-0 text-amber-300/80 hover:text-amber-100"
            aria-label="Dismiss storage notice"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {isProcessing && (
        <div className="mb-6">
          <ProcessingStepper
            status={project.status}
            progress={project.progress}
            error={project.error_message || (pipelinePaused ? pipelineError : null)}
            warning={!pipelinePaused ? pipelineError : null}
            scenes={project.scenes}
            paused={pipelinePaused}
            onResume={handleResumePipeline}
          />
        </div>
      )}

      {project.status === "cancelled" && (
        <div
          className="mb-6 p-4 border border-zinc-700 bg-zinc-900/40 rounded text-zinc-300 text-sm flex items-center gap-3"
          data-testid="cancelled-banner"
        >
          <Ban className="w-4 h-4 text-zinc-500" />
          <span>
            Cancelled.{" "}
            {project.scenes.some((s) => s.image_filename)
              ? "Your generated images are still here — Retry render to finish the video."
              : "You can delete this project and start over."}
          </span>
        </div>
      )}

      {project.status === "failed" && (
        <div
          className="mb-6 p-4 border border-rose-900 bg-rose-950/30 rounded text-rose-300 text-sm"
          data-testid="failed-banner"
        >
          Pipeline failed: {project.error_message || "unknown error"}
        </div>
      )}

      {/* Main grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Preview */}
        <div
          className={isVertical ? "lg:col-span-5" : "lg:col-span-8"}
          data-testid="preview-pane"
        >
          <div className="flex items-center justify-between mb-2">
            <span className="label-tracking">Preview</span>
            {isCompleted && (
              <span className="text-[10px] text-zinc-500 font-mono">
                Space = Play/Pause · ←/→ = Jump scene
              </span>
            )}
          </div>
          <div
            className={`relative ${isVertical ? "aspect-[9/16] max-h-[70vh] mx-auto" : "aspect-video"} bg-black border border-zinc-800 rounded-md overflow-hidden`}
            style={isVertical ? { maxWidth: "min(100%, 420px)" } : undefined}
          >
            {isCompleted && videoSrc ? (
              <>
                <video
                  ref={videoRef}
                  key={`${project.id}-${project.render_version || 0}-${project.clean_video_filename || project.video_filename}`}
                  src={videoSrc}
                  controls
                  data-testid="video-player"
                  className="w-full h-full object-contain bg-black"
                />
                <LiveLyricOverlay
                  scenes={project.scenes}
                  currentTime={previewTime}
                  style={overlayDraft}
                  baseVideoHeight={baseVideoHeight}
                  showInstrumentalHint
                />
              </>
            ) : previewImage ? (
              <>
                <img src={previewImage} alt="" className="w-full h-full object-cover" />
                <LiveLyricOverlay
                  scenes={project.scenes}
                  currentTime={previewTime || previewScene?.start || 0}
                  style={overlayDraft}
                  baseVideoHeight={baseVideoHeight}
                />
              </>
            ) : (
              <div className="w-full h-full flex items-center justify-center text-zinc-700">
                <Film className="w-12 h-12" />
              </div>
            )}
          </div>
        </div>

        {/* Customizer */}
        <div
          className={isVertical ? "lg:col-span-7" : "lg:col-span-4"}
          data-testid="customizer-pane"
        >
          <div className="flex items-center justify-between mb-2">
            <span className="label-tracking">Text overlay</span>
            {savingOverlay && <Loader2 className="w-3 h-3 animate-spin text-amber-500" />}
          </div>
          <div className="border border-zinc-800 bg-[#141414] rounded-md p-5">
            <OverlayControls style={overlayDraft} onChange={onOverlayChange} />

            <div className="mt-5 pt-5 border-t border-zinc-800/80 space-y-3">
              <button
                type="button"
                onClick={handleBakeAndDownload}
                disabled={baking || rerendering || !isCompleted}
                data-testid="bake-and-download-btn"
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded bg-amber-500 hover:bg-amber-400 text-black font-medium text-sm transition-colors disabled:opacity-40"
              >
                {baking ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Flame className="w-4 h-4" />
                )}
                {baking
                  ? "Baking…"
                  : project.last_render_burn_subtitles
                  ? "Re-bake with current style & download"
                  : "Bake lyrics into MP4 & download"}
              </button>
              <p className="text-[11px] text-zinc-500 leading-relaxed">
                {project.last_render_burn_subtitles
                  ? "Your MP4 currently has lyrics burned in. Tweak the style above and click to re-bake."
                  : "Lyrics shown over the preview are LIVE — change font, size, color, or position freely. Click above only when you want them permanently embedded into the downloadable MP4."}
              </p>

              <div className="flex items-center justify-between pt-3 border-t border-zinc-800/60">
                <span className="label-tracking flex items-center gap-1.5 text-zinc-500">
                  <Subtitles className="w-3 h-3" /> Next render bakes lyrics
                </span>
                <button
                  type="button"
                  onClick={handleToggleBurn}
                  data-testid="burn-subtitles-toggle"
                  className={`relative inline-block w-9 h-5 rounded-full transition-colors ${
                    project.burn_subtitles ? "bg-amber-500" : "bg-zinc-700"
                  }`}
                  title="Controls what a manual Re-render produces"
                >
                  <span
                    className={`absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-black transition-transform ${
                      project.burn_subtitles ? "translate-x-4" : ""
                    }`}
                  />
                </button>
              </div>
              <p className="text-[10px] text-zinc-600 leading-relaxed">
                SRT sidecar is always exported either way.
              </p>
            </div>
          </div>

          {/* Teaser panel */}
          {isCompleted && (
            <div className="mt-4 border border-zinc-800 bg-[#141414] rounded-md p-5" data-testid="teaser-panel">
              <div className="flex items-center justify-between mb-3">
                <span className="label-tracking flex items-center gap-1.5">
                  <Share2 className="w-3 h-3" /> Share teasers
                </span>
                <button
                  type="button"
                  onClick={handleStartTeaser}
                  disabled={project.teaser_status === "generating"}
                  data-testid="generate-teaser-btn"
                  className="inline-flex items-center gap-2 px-3 py-1.5 rounded border border-amber-500/40 text-amber-400 hover:bg-amber-500/10 text-xs transition-colors disabled:opacity-40"
                >
                  {project.teaser_status === "generating" ? (
                    <>
                      <Loader2 className="w-3.5 h-3.5 animate-spin" /> Cutting…
                    </>
                  ) : (
                    <>
                      <Sparkles className="w-3.5 h-3.5" />
                      {project.teaser_status === "completed" ? "Re-cut" : "Cut 15s teasers"}
                    </>
                  )}
                </button>
              </div>
              <p className="text-[11px] text-zinc-500 leading-relaxed">
                Finds the loudest 15 seconds of your song and re-cuts it for Shorts/Reels (9:16)
                and feed posts (1:1).
              </p>
              {project.teaser_status === "completed" && (
                <div className="grid grid-cols-2 gap-2 mt-3">
                  {["9:16", "1:1"].map((ratio) => (
                    <a
                      key={ratio}
                      href={teaserUrl(project.id, ratio)}
                      download={`${project.name}_teaser_${ratio}.mp4`}
                      data-testid={`download-teaser-${ratio.replace(":", "-")}`}
                      className="flex items-center gap-2 px-3 py-2 rounded border border-zinc-800 hover:border-amber-500/60 text-xs text-zinc-300 hover:text-amber-400 transition-colors"
                    >
                      <Download className="w-3 h-3" /> {ratio} teaser
                    </a>
                  ))}
                </div>
              )}
              {project.teaser_status === "failed" && project.teaser_error && (
                <div className="mt-3 text-xs text-rose-400">{project.teaser_error}</div>
              )}
            </div>
          )}
        </div>

        {/* Waveform with scene markers */}
        {!isProcessing && project.audio_filename && project.scenes.length > 0 && (
          <div className="lg:col-span-12">
            <span className="label-tracking block mb-2">Waveform &amp; scene markers</span>
            <Waveform
              ref={waveformRef}
              audioUrl={audioUrl(project.id)}
              scenes={project.scenes}
              onSceneJump={(idx, startSec) => scrollToScene(idx, startSec)}
              onSceneStartChange={updateSceneStart}
              onTimeUpdate={setPreviewTime}
              onPlayStart={() => {
                if (videoRef.current && !videoRef.current.paused) {
                  videoRef.current.pause();
                }
              }}
            />
          </div>
        )}

        {/* Timeline */}
        <div className="lg:col-span-12" data-testid="timeline-pane">
          <div className="flex items-center justify-between mb-3">
            <span className="label-tracking">Timeline · {project.scenes.length} scenes</span>
            <span className="text-[11px] text-zinc-500">
              Click a scene to edit lyric, AI prompt, timing, or style
            </span>
          </div>
          <div className="bg-[#0a0a0a] border border-zinc-800 rounded-md p-4 overflow-x-auto timeline-scroll">
            {project.scenes.length === 0 ? (
              <div className="text-zinc-600 text-sm py-8 text-center">
                Scenes will appear here once transcription finishes.
              </div>
            ) : (
              <div className="flex gap-4">
                {project.scenes.map((scene) => (
                  <TimelineScene
                    key={scene.idx}
                    scene={scene}
                    imgUrl={
                      scene.image_filename
                        ? projectFileUrl(project, scene.image_filename)
                        : null
                    }
                    onRegenerate={handleRegenerate}
                    onEdit={(s) => setEditingScene(s)}
                    isActive={activeIdx === scene.idx}
                    aspectRatio={project.aspect_ratio}
                    projectStyle={project.style}
                  />
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      <SceneEditDialog
        open={!!editingScene}
        onOpenChange={(v) => !v && setEditingScene(null)}
        projectId={project.id}
        scene={editingScene}
        audioDuration={project.audio_duration}
        prevSceneEnd={
          editingScene && editingScene.idx > 0
            ? project.scenes[editingScene.idx - 1].end
            : 0
        }
        projectStyle={presetByKey(project.style).label}
        onSave={handleSaveScene}
        onRegenerate={handleDialogRegenerate}
      />
    </div>
  );
}
