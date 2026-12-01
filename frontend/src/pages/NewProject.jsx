import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "@/context/AuthContext";
import {
  createProjectWithUpload,
  createProjectFromUrl,
  getProviders,
} from "@/lib/api";
import { STYLE_PRESETS } from "@/lib/stylePresets";
import { toast } from "sonner";
import {
  Upload,
  Music,
  ArrowRight,
  Loader2,
  Monitor,
  Smartphone,
  Subtitles,
  Link2,
  Repeat,
  Calculator,
  KeyRound,
} from "lucide-react";

const IMAGE_COSTS = {
  grok: { low: 0.04, medium: 0.06, high: 0.06 },
  gemini: { low: 0.045, medium: 0.045, high: 0.045 },
  openai: { low: 0.006, medium: 0.015, high: 0.052 },
};

function fmtDur(sec) {
  if (!sec || !isFinite(sec)) return "~3:30";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export default function NewProject() {
  const [source, setSource] = useState("upload"); // "upload" | "url"
  const [file, setFile] = useState(null);
  const [audioDurationSec, setAudioDurationSec] = useState(0);
  const [url, setUrl] = useState("");
  const [name, setName] = useState("");
  const [grouping, setGrouping] = useState(1);
  const [imagesPerScene, setImagesPerScene] = useState(1);
  const [style, setStyle] = useState("cinematic");
  const [customStyle, setCustomStyle] = useState("");
  const [aspectRatio, setAspectRatio] = useState("16:9");
  const [resolution, setResolution] = useState("720p");
  const [imageQuality, setImageQuality] = useState("low");
  const [imageProvider, setImageProvider] = useState("openai");
  const [promptProvider, setPromptProvider] = useState("gemini");
  const [reuseChorus, setReuseChorus] = useState(true);
  const [providersData, setProvidersData] = useState(null);
  const [burnSubtitles, setBurnSubtitles] = useState(true);
  const [dragging, setDragging] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [uploadPct, setUploadPct] = useState(0);
  const inputRef = useRef(null);
  const navigate = useNavigate();
  const { user } = useAuth();

  useEffect(() => {
    getProviders()
      .then((data) => {
        setProvidersData(data);
        if (data.defaults?.image_provider) setImageProvider(data.defaults.image_provider);
        if (data.defaults?.prompt_provider) setPromptProvider(data.defaults.prompt_provider);
      })
      .catch(() => {});
  }, [user?.id]);

  const handleFile = (f) => {
    const allowed = [".mp3", ".wav", ".mp4", ".m4a", ".webm"];
    const ext = "." + f.name.split(".").pop().toLowerCase();
    if (!allowed.includes(ext)) {
      toast.error(`Unsupported format. Use ${allowed.join(", ")}`);
      return;
    }
    if (f.size > 50 * 1024 * 1024) {
      toast.error("File too large (max 50 MB)");
      return;
    }
    setFile(f);
    if (!name) setName(f.name.replace(/\.[^.]+$/, ""));

    // Read duration via browser Audio element for live cost estimation
    try {
      const objUrl = URL.createObjectURL(f);
      const audioEl = new Audio(objUrl);
      audioEl.addEventListener("loadedmetadata", () => {
        if (isFinite(audioEl.duration) && audioEl.duration > 0) {
          setAudioDurationSec(audioEl.duration);
        }
        URL.revokeObjectURL(objUrl);
      });
      audioEl.addEventListener("error", () => URL.revokeObjectURL(objUrl));
    } catch {
      setAudioDurationSec(0);
    }
  };

  const onDrop = (e) => {
    e.preventDefault();
    setDragging(false);
    const f = e.dataTransfer.files?.[0];
    if (f) handleFile(f);
  };

  // Live scene & cost estimate
  const estimate = useMemo(() => {
    const dur = audioDurationSec > 0 ? audioDurationSec : 210; // default 3:30 estimate
    const avgSceneSec = grouping === 2 ? 7.5 : 4.2;
    const rawScenes = Math.max(4, Math.round(dur / avgSceneSec));
    const uniqueScenes = reuseChorus ? Math.max(3, Math.round(rawScenes * 0.7)) : rawScenes;
    const totalImages = uniqueScenes * imagesPerScene;
    const unitPrice = IMAGE_COSTS[imageProvider]?.[imageQuality] ?? 0.02;
    const estCost = totalImages * unitPrice + (promptProvider !== "none" ? 0.01 : 0);
    return {
      durKnown: audioDurationSec > 0,
      dur,
      rawScenes,
      totalImages,
      estCost,
    };
  }, [audioDurationSec, grouping, imagesPerScene, reuseChorus, imageProvider, imageQuality, promptProvider]);

  const onSubmit = async () => {
    if (source === "upload") {
      if (!file) return toast.error("Please select an audio file");
      if (!name.trim()) return toast.error("Please enter a project name");
    } else {
      if (!url.trim()) return toast.error("Paste a URL to import");
      if (!/^https?:\/\//i.test(url.trim())) {
        return toast.error("URL must start with http:// or https://");
      }
    }
    if (style === "other" && !customStyle.trim()) {
      return toast.error("Describe your custom style or pick a preset");
    }

    setSubmitting(true);
    setUploadPct(0);
    try {
      let proj;
      if (source === "upload") {
        proj = await createProjectWithUpload(
          file,
          {
            name: name.trim(),
            phrase_grouping: grouping,
            images_per_scene: imagesPerScene,
            style,
            aspect_ratio: aspectRatio,
            resolution,
            image_quality: imageQuality,
            image_provider: imageProvider,
            prompt_provider: promptProvider,
            reuse_chorus_images: reuseChorus,
            burn_subtitles: burnSubtitles,
            ...(style === "other" ? { custom_style: customStyle.trim() } : {}),
          },
          (pct) => setUploadPct(pct),
        );
      } else {
        toast.message("Fetching audio from URL…", { duration: 6000 });
        proj = await createProjectFromUrl({
          url: url.trim(),
          name: name.trim() || undefined,
          phrase_grouping: grouping,
          images_per_scene: imagesPerScene,
          style,
          aspect_ratio: aspectRatio,
          resolution,
          image_quality: imageQuality,
          image_provider: imageProvider,
          prompt_provider: promptProvider,
          reuse_chorus_images: reuseChorus,
          burn_subtitles: burnSubtitles,
          custom_style: style === "other" ? customStyle.trim() : null,
        });
      }
      toast.success("Project created — starting pipeline");
      navigate(`/editor/${proj.id}`);
    } catch (e) {
      toast.error(e.response?.data?.detail || e.message || "Failed to create project");
    } finally {
      setSubmitting(false);
    }
  };

  const canSubmit =
    !submitting &&
    (source === "upload" ? Boolean(file && name.trim()) : Boolean(url.trim()));

  const hasGoogleKey = providersData ? Boolean(providersData.keys?.google) : true;
  const hasAnyImageKey = providersData
    ? Boolean(providersData.keys?.openai || providersData.keys?.xai || providersData.keys?.google)
    : true;

  return (
    <div className="max-w-3xl mx-auto px-6 py-12">
      <span className="label-tracking text-amber-500">Step 01</span>
      <h1
        className="text-4xl sm:text-5xl font-light tracking-tight mt-2 mb-2"
        style={{ fontFamily: "Outfit" }}
      >
        Drop your track.
      </h1>
      <p className="text-sm text-zinc-400 mb-6 max-w-lg leading-relaxed">
        Upload an audio file (up to 50 MB) or paste a song URL. We&apos;ll transcribe every lyric,
        paint distinct scenes, and render a frame-accurate video natively with FFmpeg.
      </p>

      {(!hasGoogleKey || !hasAnyImageKey) && (
        <div
          data-testid="missing-keys-banner"
          className="mb-6 p-4 rounded-md border border-amber-500/40 bg-amber-500/10 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
        >
          <div className="flex items-start gap-3">
            <KeyRound className="w-4 h-4 text-amber-400 mt-0.5 flex-shrink-0" />
            <div className="text-xs text-amber-200/90 leading-relaxed">
              {!hasGoogleKey
                ? "Google AI API key is needed for lyric transcription."
                : "Add at least one AI image provider key (OpenAI, Grok, or Google) to paint scenes."}{" "}
              Paste your keys directly in the API Keys tab — no sign-in required.
            </div>
          </div>
          <Link
            to="/settings"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-amber-500 text-black text-xs font-medium hover:bg-amber-400 flex-shrink-0 self-start sm:self-auto"
          >
            <KeyRound className="w-3.5 h-3.5" /> Configure Keys
          </Link>
        </div>
      )}

      {/* Source mode switcher */}
      <div className="inline-flex rounded-md border border-zinc-800 bg-[#141414] p-1 mb-5">
        <button
          type="button"
          onClick={() => setSource("upload")}
          data-testid="source-upload-tab"
          className={`inline-flex items-center gap-2 px-4 py-2 rounded text-xs font-medium transition-colors ${
            source === "upload"
              ? "bg-amber-500 text-black"
              : "text-zinc-400 hover:text-zinc-200"
          }`}
        >
          <Upload className="w-3.5 h-3.5" /> Upload file
        </button>
        <button
          type="button"
          onClick={() => setSource("url")}
          data-testid="source-url-tab"
          className={`inline-flex items-center gap-2 px-4 py-2 rounded text-xs font-medium transition-colors ${
            source === "url"
              ? "bg-amber-500 text-black"
              : "text-zinc-400 hover:text-zinc-200"
          }`}
        >
          <Link2 className="w-3.5 h-3.5" /> Import from URL
        </button>
      </div>

      {source === "upload" ? (
        <div
          data-testid="upload-zone"
          onDrop={onDrop}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onClick={() => inputRef.current?.click()}
          className={`upload-zone cursor-pointer rounded-md p-12 text-center ${
            dragging ? "dragging" : ""
          }`}
        >
          <input
            ref={inputRef}
            type="file"
            accept=".mp3,.wav,.mp4,.m4a,.webm,audio/*"
            onChange={(e) => e.target.files?.[0] && handleFile(e.target.files[0])}
            className="hidden"
            data-testid="file-input"
          />
          {file ? (
            <div className="flex flex-col items-center gap-2.5">
              <Music className="w-10 h-10 text-amber-500" />
              <p className="text-zinc-100 font-medium" data-testid="selected-file-name">
                {file.name}
              </p>
              <p className="text-xs text-zinc-500 tabular-nums">
                {(file.size / 1024 / 1024).toFixed(2)} MB
                {audioDurationSec > 0 ? ` · ${fmtDur(audioDurationSec)}` : ""}
              </p>
              <p className="text-xs text-amber-500 mt-1">Click to replace file</p>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-4">
              <Upload className="w-12 h-12 text-zinc-600" />
              <p className="text-zinc-300">Drop an audio file or click to browse</p>
              <p className="text-xs text-zinc-600">MP3 · WAV · MP4 · M4A · WEBM · max 50 MB</p>
            </div>
          )}
        </div>
      ) : (
        <div className="border border-zinc-800 bg-[#141414] rounded-md p-6" data-testid="url-import-box">
          <label className="label-tracking block mb-2">Song or video URL</label>
          <input
            type="url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://www.youtube.com/watch?v=... or SoundCloud / Suno / direct audio link"
            data-testid="url-input"
            className="w-full bg-[#0a0a0a] border border-zinc-800 focus:border-amber-500 outline-none rounded px-4 py-3 text-sm transition-colors"
          />
          <p className="text-[11px] text-zinc-500 mt-2">
            Supports YouTube, SoundCloud, Bandcamp, Vimeo, Suno, and direct MP3/WAV links via yt-dlp.
          </p>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6 mt-10">
        <div>
          <label className="label-tracking block mb-2">
            Project name {source === "url" && <span className="text-zinc-600">(optional)</span>}
          </label>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={source === "url" ? "Auto-detected from URL" : "Untitled"}
            data-testid="project-name-input"
            className="w-full bg-[#141414] border border-zinc-800 focus:border-amber-500 outline-none rounded px-4 py-3 text-sm transition-colors"
          />
        </div>
        <div>
          <label className="label-tracking block mb-2">Phrase grouping</label>
          <div className="grid grid-cols-2 gap-2">
            {[1, 2].map((n) => (
              <button
                key={n}
                type="button"
                onClick={() => setGrouping(n)}
                data-testid={`grouping-${n}`}
                className={`px-4 py-3 rounded border text-sm transition-colors ${
                  grouping === n
                    ? "border-amber-500 bg-amber-500/10 text-amber-400"
                    : "border-zinc-800 text-zinc-300 hover:border-zinc-700"
                }`}
              >
                {n === 1 ? "Every line" : "Every 2 lines"}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Aspect ratio + resolution */}
      <div className="mt-8 grid grid-cols-1 md:grid-cols-2 gap-6">
        <div>
          <label className="label-tracking block mb-2">Aspect ratio</label>
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => setAspectRatio("16:9")}
              data-testid="aspect-16-9"
              className={`flex items-center gap-3 px-4 py-3 rounded border text-sm transition-colors ${
                aspectRatio === "16:9"
                  ? "border-amber-500 bg-amber-500/10 text-amber-400"
                  : "border-zinc-800 text-zinc-300 hover:border-zinc-700"
              }`}
            >
              <Monitor className="w-4 h-4" />
              <span className="flex-1 text-left">
                <span className="block">Landscape</span>
                <span className="block text-[10px] text-zinc-500 tracking-widest">
                  16:9 · YouTube
                </span>
              </span>
            </button>
            <button
              type="button"
              onClick={() => setAspectRatio("9:16")}
              data-testid="aspect-9-16"
              className={`flex items-center gap-3 px-4 py-3 rounded border text-sm transition-colors ${
                aspectRatio === "9:16"
                  ? "border-amber-500 bg-amber-500/10 text-amber-400"
                  : "border-zinc-800 text-zinc-300 hover:border-zinc-700"
              }`}
            >
              <Smartphone className="w-4 h-4" />
              <span className="flex-1 text-left">
                <span className="block">Portrait</span>
                <span className="block text-[10px] text-zinc-500 tracking-widest">
                  9:16 · Shorts / Reels
                </span>
              </span>
            </button>
          </div>
        </div>

        <div>
          <label className="label-tracking block mb-2">Resolution</label>
          <div className="grid grid-cols-2 gap-2">
            {[
              { v: "720p", label: "720p", hint: "Faster · 1280×720" },
              { v: "1080p", label: "1080p", hint: "HD · 1920×1080" },
            ].map((r) => (
              <button
                key={r.v}
                type="button"
                onClick={() => setResolution(r.v)}
                data-testid={`resolution-${r.v}`}
                className={`px-4 py-3 rounded border text-sm text-left transition-colors ${
                  resolution === r.v
                    ? "border-amber-500 bg-amber-500/10 text-amber-400"
                    : "border-zinc-800 text-zinc-300 hover:border-zinc-700"
                }`}
              >
                <span className="block">{r.label}</span>
                <span className="block text-[10px] text-zinc-500 tracking-widest">{r.hint}</span>
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* AI Model Selection */}
      <div className="mt-8 grid grid-cols-1 md:grid-cols-2 gap-6">
        <div>
          <div className="flex items-baseline justify-between mb-2">
            <label className="label-tracking">Image Generator</label>
            <span className="text-[11px] text-zinc-500">1–6¢ per image</span>
          </div>
          <div className="grid grid-cols-3 gap-2">
            {[
              { id: "grok", label: "Grok Imagine", cost: "~$0.04", hint: "Cinematic" },
              { id: "gemini", label: "Nano Banana", cost: "~$0.045", hint: "Vivid" },
              { id: "openai", label: "OpenAI GPT", cost: "~$0.006+", hint: "Best value" },
            ].map((p) => {
              const avail = providersData?.image_providers?.find((x) => x.name === p.id)?.available ?? true;
              return (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => setImageProvider(p.id)}
                  className={`px-3 py-3 rounded border text-sm text-left transition-colors ${
                    imageProvider === p.id
                      ? "border-amber-500 bg-amber-500/10 text-amber-400"
                      : "border-zinc-800 text-zinc-300 hover:border-zinc-700"
                  } ${!avail ? "opacity-50" : ""}`}
                >
                  <span className="block font-medium truncate" style={{ fontFamily: "Outfit" }}>
                    {p.label}
                  </span>
                  <span className="block text-[11px] text-zinc-400 tabular-nums mt-0.5">{p.cost}</span>
                  <span className="block text-[10px] text-zinc-500 mt-0.5">
                    {avail ? p.hint : "No key"}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        <div>
          <div className="flex items-baseline justify-between mb-2">
            <label className="label-tracking">Art Director (Prompts)</label>
            <span className="text-[11px] text-zinc-500">~1–2¢ per song</span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            {[
              { id: "gemini", label: "Gemini", hint: "Fast & creative" },
              { id: "openai", label: "ChatGPT", hint: "Balanced" },
              { id: "claude", label: "Claude", hint: "Storytelling" },
              { id: "grok", label: "Grok", hint: "Bold" },
              { id: "none", label: "Template", hint: "Direct lyrics" },
            ].map((p) => {
              const avail = providersData?.prompt_providers?.find((x) => x.name === p.id)?.available ?? true;
              return (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => setPromptProvider(p.id)}
                  className={`px-3 py-2.5 rounded border text-sm text-left transition-colors ${
                    promptProvider === p.id
                      ? "border-amber-500 bg-amber-500/10 text-amber-400"
                      : "border-zinc-800 text-zinc-300 hover:border-zinc-700"
                  } ${!avail ? "opacity-50" : ""}`}
                >
                  <span className="block font-medium truncate" style={{ fontFamily: "Outfit" }}>
                    {p.label}
                  </span>
                  <span className="block text-[10px] text-zinc-500 mt-0.5">
                    {avail ? p.hint : "No key"}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Chorus image reuse toggle */}
      <div className="mt-6">
        <button
          type="button"
          onClick={() => setReuseChorus((v) => !v)}
          className={`w-full flex items-center justify-between px-4 py-3 rounded border text-sm transition-colors ${
            reuseChorus
              ? "border-amber-500/40 bg-amber-500/5 text-amber-300"
              : "border-zinc-800 text-zinc-400 hover:border-zinc-700"
          }`}
        >
          <div className="flex items-center gap-3">
            <Repeat className="w-4 h-4 text-amber-500" />
            <div className="text-left">
              <span className="block font-medium">Reuse chorus scene images</span>
              <span className="block text-[11px] text-zinc-500">
                Identical repeated lyric phrases reuse the first visual, saving ~25–40% on AI image costs.
              </span>
            </div>
          </div>
          <span
            className={`w-9 h-5 rounded-full transition-colors relative inline-block ${
              reuseChorus ? "bg-amber-500" : "bg-zinc-700"
            }`}
          >
            <span
              className={`absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-black transition-transform ${
                reuseChorus ? "translate-x-4" : ""
              }`}
            />
          </span>
        </button>
      </div>

      {/* Image quality tier */}
      <div className="mt-8">
        <div className="flex items-baseline justify-between mb-2">
          <label className="label-tracking">Image quality tier</label>
          <span className="text-[11px] text-zinc-500">Applies to OpenAI / Grok</span>
        </div>
        <div data-testid="image-quality-grid" className="grid grid-cols-1 md:grid-cols-3 gap-2">
          {[
            { v: "low", label: "Low (Standard)", hint: "Fastest · most economical" },
            { v: "medium", label: "Medium", hint: "Balanced clarity" },
            { v: "high", label: "High", hint: "Maximum detail" },
          ].map((q) => (
            <button
              key={q.v}
              type="button"
              onClick={() => setImageQuality(q.v)}
              data-testid={`image-quality-${q.v}`}
              className={`px-4 py-3 rounded border text-sm text-left transition-colors ${
                imageQuality === q.v
                  ? "border-amber-500 bg-amber-500/10 text-amber-400"
                  : "border-zinc-800 text-zinc-300 hover:border-zinc-700"
              }`}
            >
              <span className="block font-medium" style={{ fontFamily: "Outfit" }}>
                {q.label}
              </span>
              <span className="block text-[10px] text-zinc-600 mt-1">{q.hint}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Images per scene + Burn subtitles */}
      <div className="mt-8 grid grid-cols-1 md:grid-cols-2 gap-6">
        <div>
          <label className="label-tracking block mb-2">Images per scene</label>
          <div className="grid grid-cols-3 gap-2">
            {[1, 2, 3].map((n) => (
              <button
                key={n}
                type="button"
                onClick={() => setImagesPerScene(n)}
                data-testid={`images-per-scene-${n}`}
                className={`px-3 py-3 rounded border text-sm transition-colors ${
                  imagesPerScene === n
                    ? "border-amber-500 bg-amber-500/10 text-amber-400"
                    : "border-zinc-800 text-zinc-300 hover:border-zinc-700"
                }`}
              >
                {n}
              </button>
            ))}
          </div>
          <p className="text-[10px] text-zinc-600 mt-2 tracking-wider">
            More images = more variety + longer generation
          </p>
        </div>

        <div>
          <label className="label-tracking block mb-2">Subtitles</label>
          <button
            type="button"
            onClick={() => setBurnSubtitles((v) => !v)}
            data-testid="burn-subtitles-toggle"
            className={`w-full flex items-center gap-3 px-4 py-3 rounded border text-sm transition-colors text-left ${
              burnSubtitles
                ? "border-amber-500 bg-amber-500/10 text-amber-400"
                : "border-zinc-800 text-zinc-400 hover:border-zinc-700"
            }`}
          >
            <Subtitles className="w-4 h-4" />
            <span className="flex-1">
              <span className="block">Burn lyrics into MP4</span>
              <span className="block text-[10px] text-zinc-500 tracking-widest mt-0.5">
                SRT sidecar is always exported
              </span>
            </span>
            <span
              className={`relative inline-block w-9 h-5 rounded-full transition-colors ${
                burnSubtitles ? "bg-amber-500" : "bg-zinc-700"
              }`}
            >
              <span
                className={`absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-black transition-transform ${
                  burnSubtitles ? "translate-x-4" : ""
                }`}
              />
            </span>
          </button>
        </div>
      </div>

      {/* Visual style */}
      <div className="mt-8">
        <div className="flex items-baseline justify-between mb-3">
          <label className="label-tracking">Visual style</label>
          <span className="text-[11px] text-zinc-500">Applied to every scene image</span>
        </div>
        <div data-testid="style-grid" className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2">
          {STYLE_PRESETS.map((p) => (
            <button
              key={p.key}
              type="button"
              onClick={() => setStyle(p.key)}
              data-testid={`style-${p.key}`}
              className={`relative group overflow-hidden rounded border text-left p-3 transition-colors ${
                style === p.key
                  ? "border-amber-500 bg-amber-500/10"
                  : "border-zinc-800 hover:border-zinc-700 bg-[#141414]"
              }`}
            >
              <div
                className="absolute inset-0 opacity-30 group-hover:opacity-45 transition-opacity"
                style={{ background: p.swatch }}
              />
              <div className="relative">
                <div
                  className={`text-sm font-medium tracking-tight ${
                    style === p.key ? "text-amber-400" : "text-zinc-100"
                  }`}
                  style={{ fontFamily: "Outfit" }}
                >
                  {p.label}
                </div>
                <div className="text-[10px] text-zinc-400 mt-0.5 leading-snug">{p.hint}</div>
              </div>
            </button>
          ))}
        </div>

        {style === "other" && (
          <div className="mt-4" data-testid="custom-style-wrapper">
            <label className="label-tracking block mb-2">Describe your custom style</label>
            <textarea
              value={customStyle}
              onChange={(e) => setCustomStyle(e.target.value)}
              data-testid="custom-style-input"
              rows={3}
              placeholder='e.g. "claymation stop-motion with felted textures and a storybook palette"'
              className="w-full bg-[#141414] border border-zinc-800 focus:border-amber-500 outline-none rounded px-4 py-3 text-sm transition-colors resize-none"
            />
            <p className="text-[11px] text-zinc-500 mt-1">
              This description will be appended to every scene&apos;s image prompt.
            </p>
          </div>
        )}
      </div>

      {/* Live estimate & upload progress */}
      <div className="mt-10 border border-zinc-800 bg-[#141414] rounded-md p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="flex items-start gap-3">
          <Calculator className="w-4 h-4 text-amber-500 mt-0.5 flex-shrink-0" />
          <div className="text-xs text-zinc-400 leading-relaxed">
            <span className="text-zinc-200 font-medium">
              Estimated: ~{estimate.rawScenes} scenes · ~{estimate.totalImages} AI images
            </span>{" "}
            <span className="text-zinc-500">
              ({estimate.durKnown ? `${fmtDur(estimate.dur)} track` : "est. 3:30 track"})
            </span>
            <div className="text-[11px] text-zinc-500 mt-0.5">
              Approx. API cost: <span className="text-amber-400 font-mono">~${estimate.estCost.toFixed(2)}</span>
              {reuseChorus ? " (chorus reuse on)" : ""}
            </div>
          </div>
        </div>

        <button
          type="button"
          onClick={onSubmit}
          disabled={!canSubmit}
          data-testid="submit-project-btn"
          className="inline-flex items-center justify-center gap-2 px-6 py-3 rounded bg-amber-500 hover:bg-amber-400 text-black font-medium disabled:opacity-40 disabled:cursor-not-allowed transition-colors flex-shrink-0"
        >
          {submitting ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              {source === "upload" && uploadPct > 0 && uploadPct < 100
                ? `Uploading ${uploadPct}%…`
                : "Creating…"}
            </>
          ) : (
            <>
              Forge the video <ArrowRight className="w-4 h-4" />
            </>
          )}
        </button>
      </div>
    </div>
  );
}
