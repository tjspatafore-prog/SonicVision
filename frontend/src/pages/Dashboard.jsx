import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "@/context/AuthContext";
import { listProjects, deleteProject, fileUrl } from "@/lib/api";
import { toast } from "sonner";
import { Plus, Film, Loader2, Trash2, Music, AlertCircle, Ban, Search, KeyRound } from "lucide-react";

function statusMeta(s) {
  const map = {
    created: { label: "Queued", color: "text-zinc-400" },
    transcribing: { label: "Transcribing", color: "text-amber-400" },
    generating_images: { label: "Generating Scenes", color: "text-amber-400" },
    rendering: { label: "Rendering", color: "text-amber-400" },
    completed: { label: "Ready", color: "text-emerald-400" },
    failed: { label: "Failed", color: "text-rose-400" },
    cancelled: { label: "Cancelled", color: "text-zinc-500" },
  };
  return map[s] || { label: s, color: "text-zinc-400" };
}

function fmtDur(sec) {
  if (!sec || !isFinite(sec)) return null;
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export default function Dashboard() {
  const [projects, setProjects] = useState([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const navigate = useNavigate();
  const { user } = useAuth();

  const refresh = async () => {
    try {
      const data = await listProjects();
      setProjects(data);
    } catch {
      toast.error("Failed to load projects");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setLoading(true);
    refresh();
  }, [user?.id]);

  // Smart polling: only poll while at least one project is actively processing
  const hasActive = useMemo(
    () =>
      projects.some(
        (p) =>
          ["created", "transcribing", "generating_images", "rendering"].includes(p.status) ||
          p.teaser_status === "generating",
      ),
    [projects],
  );

  useEffect(() => {
    if (!hasActive) return;
    const interval = setInterval(refresh, 4000);
    return () => clearInterval(interval);
  }, [hasActive]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return projects;
    return projects.filter(
      (p) =>
        (p.name || "").toLowerCase().includes(q) ||
        (p.style || "").toLowerCase().includes(q),
    );
  }, [projects, query]);

  const handleDelete = async (id, e) => {
    e.stopPropagation();
    e.preventDefault();
    if (!window.confirm("Delete this project?")) return;
    try {
      await deleteProject(id);
      toast.success("Project deleted");
      refresh();
    } catch {
      toast.error("Delete failed");
    }
  };

  return (
    <div className="max-w-[1400px] mx-auto px-6 md:px-10 py-10">
      {/* Studio CSS Hero (zero third-party image dependencies) */}
      <section
        data-testid="dashboard-hero"
        className="relative overflow-hidden rounded-md border border-zinc-800 mb-12 bg-[#0d0d0d]"
        style={{ height: 290 }}
      >
        <div
          className="absolute inset-0 pointer-events-none"
          style={{
            background:
              "radial-gradient(circle at 80% 30%, rgba(245, 158, 11, 0.20), transparent 52%), radial-gradient(circle at 20% 80%, rgba(245, 158, 11, 0.08), transparent 45%), linear-gradient(120deg, #09090b 0%, #141416 60%, #1c1408 100%)",
          }}
        />
        <div className="relative h-full flex flex-col justify-center px-8 md:px-14 max-w-2xl">
          <span className="label-tracking text-amber-500 mb-3">SonicVision AI</span>
          <h1
            className="text-4xl sm:text-5xl font-light tracking-tight mb-3 text-zinc-50"
            style={{ fontFamily: "Outfit" }}
          >
            Turn songs into cinematic music videos.
          </h1>
          <p className="text-sm text-zinc-400 mb-6 max-w-md leading-relaxed">
            Upload audio or paste a link. We align every word, direct unique artwork per lyric,
            and render natively with FFmpeg — zero drift.
          </p>
          <div className="flex items-center gap-3 flex-wrap">
            <button
              type="button"
              onClick={() => navigate("/new")}
              data-testid="hero-new-project-btn"
              className="inline-flex items-center gap-2 px-5 py-3 rounded bg-amber-500 hover:bg-amber-400 text-black font-medium transition-colors"
            >
              <Plus className="w-4 h-4" /> Start a new video
            </button>
            <Link
              to="/settings"
              data-testid="hero-account-keys-link"
              className="inline-flex items-center gap-2 px-4 py-3 rounded border border-zinc-700 hover:border-amber-500/60 text-zinc-200 hover:text-amber-400 text-sm transition-colors"
            >
              <KeyRound className="w-4 h-4" /> {user ? "Manage API keys" : "Sign in & add API keys"}
            </Link>
          </div>
        </div>
      </section>

      {/* Projects */}
      <div className="flex items-center justify-between mb-6 gap-4 flex-wrap">
        <div className="flex items-baseline gap-3">
          <h2 className="text-2xl font-normal tracking-tight" style={{ fontFamily: "Outfit" }}>
            Your projects
          </h2>
          <span className="label-tracking">{projects.length} total</span>
        </div>

        {projects.length > 3 && (
          <div className="relative w-full sm:w-64">
            <Search className="w-3.5 h-3.5 text-zinc-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search projects..."
              className="w-full bg-[#141414] border border-zinc-800 focus:border-amber-500 outline-none rounded pl-8 pr-3 py-1.5 text-xs text-zinc-200 transition-colors"
            />
          </div>
        )}
      </div>

      {loading ? (
        <div className="flex items-center gap-3 text-zinc-500 py-12">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading...
        </div>
      ) : projects.length === 0 ? (
        <div
          data-testid="empty-state"
          className="border border-dashed border-zinc-800 rounded-md p-12 text-center"
        >
          <Film className="w-10 h-10 mx-auto text-zinc-700 mb-4" />
          <p className="text-zinc-400 mb-4">No projects yet. Make your first music video.</p>
          <Link
            to="/new"
            data-testid="empty-new-link"
            className="inline-flex items-center gap-2 px-4 py-2 rounded bg-amber-500 text-black font-medium hover:bg-amber-400"
          >
            <Plus className="w-4 h-4" /> Create project
          </Link>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
          {filtered.map((p) => {
            const meta = statusMeta(p.status);
            const firstSceneImg = p.scenes?.find((s) => s.image_filename)?.image_filename;
            const thumb = firstSceneImg ? fileUrl(p.id, firstSceneImg) : null;
            const isVertical = p.aspect_ratio === "9:16";
            const durLabel = fmtDur(p.audio_duration);
            return (
              <Link
                key={p.id}
                to={`/editor/${p.id}`}
                data-testid={`project-card-${p.id}`}
                className="group block border border-zinc-800 hover:border-amber-500/60 bg-[#141414] rounded-md overflow-hidden transition-colors"
              >
                <div
                  className="relative bg-[#0f0f0f] overflow-hidden"
                  style={{ aspectRatio: isVertical ? "9 / 16" : "16 / 9" }}
                >
                  {thumb ? (
                    <img
                      src={thumb}
                      alt={p.name}
                      className="w-full h-full object-cover transition-transform duration-500 group-hover:scale-105"
                    />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center text-zinc-700">
                      <Music className="w-10 h-10" />
                    </div>
                  )}
                  {p.status !== "completed" &&
                    p.status !== "failed" &&
                    p.status !== "cancelled" && (
                      <div className="absolute bottom-0 left-0 right-0 h-1 bg-zinc-900">
                        <div
                          className="h-full bg-amber-500 transition-all"
                          style={{ width: `${p.progress || 0}%` }}
                        />
                      </div>
                    )}
                  <div className="absolute top-2 left-2 flex items-center gap-1.5">
                    <span className="text-[10px] px-2 py-0.5 rounded bg-black/75 border border-zinc-700 text-zinc-300 font-mono tabular-nums">
                      {p.aspect_ratio} · {p.resolution || "720p"}
                    </span>
                    {durLabel && (
                      <span className="text-[10px] px-2 py-0.5 rounded bg-black/75 border border-zinc-700 text-zinc-300 font-mono tabular-nums">
                        {durLabel}
                      </span>
                    )}
                  </div>
                </div>
                <div className="p-4">
                  <div className="flex items-start justify-between mb-1 gap-2">
                    <h3
                      className="text-base font-medium tracking-tight truncate text-zinc-100"
                      style={{ fontFamily: "Outfit" }}
                    >
                      {p.name}
                    </h3>
                    <button
                      type="button"
                      onClick={(e) => handleDelete(p.id, e)}
                      data-testid={`delete-project-${p.id}`}
                      className="p-1 text-zinc-600 hover:text-rose-400 transition-colors"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                  <div className={`flex items-center gap-2 text-xs ${meta.color}`}>
                    {p.status === "failed" ? (
                      <AlertCircle className="w-3 h-3" />
                    ) : p.status === "completed" ? (
                      <Film className="w-3 h-3" />
                    ) : p.status === "cancelled" ? (
                      <Ban className="w-3 h-3" />
                    ) : (
                      <Loader2 className="w-3 h-3 animate-spin" />
                    )}
                    <span className="label-tracking">{meta.label}</span>
                    <span className="text-zinc-600">·</span>
                    <span className="text-zinc-500 normal-case tracking-normal">
                      {p.scenes?.length || 0} scenes
                    </span>
                    {p.image_provider && (
                      <>
                        <span className="text-zinc-600">·</span>
                        <span className="text-[10px] uppercase font-mono text-zinc-500">
                          {p.image_provider}
                        </span>
                      </>
                    )}
                  </div>
                </div>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
