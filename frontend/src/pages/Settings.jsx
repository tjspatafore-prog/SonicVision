import { useCallback, useEffect, useState } from "react";
import {
  deletePublicKey,
  getPublicKeys,
  getStoredBrowserKeys,
  removeStoredBrowserKey,
  savePublicKeys,
  saveStoredBrowserKeys,
  testPublicKey,
} from "@/lib/api";
import { toast } from "sonner";
import {
  CheckCircle2,
  Eye,
  EyeOff,
  ExternalLink,
  KeyRound,
  Loader2,
  Save,
  ShieldCheck,
  Trash2,
  XCircle,
} from "lucide-react";

const PROVIDER_META = [
  {
    id: "google",
    label: "Google AI (Gemini)",
    required: true,
    desc: "Powers lyric transcription (Gemini 2.5 Pro) plus optional Nano Banana images & Gemini Art Director.",
    placeholder: "AIzaSy...",
    docsUrl: "https://aistudio.google.com/apikey",
  },
  {
    id: "openai",
    label: "OpenAI",
    desc: "GPT Image generation (~$0.006/img), ChatGPT Art Director, and Whisper word-timing fallback.",
    placeholder: "sk-proj-...",
    docsUrl: "https://platform.openai.com/api-keys",
  },
  {
    id: "xai",
    label: "xAI (Grok)",
    desc: "Grok Imagine high-detail scene artwork and Grok Art Director prompts.",
    placeholder: "xai-...",
    docsUrl: "https://console.x.ai/",
  },
  {
    id: "anthropic",
    label: "Anthropic (Claude)",
    desc: "Claude Art Director for cinematic multi-scene visual storytelling.",
    placeholder: "sk-ant-...",
    docsUrl: "https://console.anthropic.com/settings/keys",
  },
  {
    id: "deepgram",
    label: "Deepgram",
    desc: "Nova-3 acoustic word-level alignment for crisp Karaoke & Kinetic lyric sync.",
    placeholder: "Token...",
    docsUrl: "https://console.deepgram.com/",
  },
];

function maskLocal(raw) {
  const s = (raw || "").trim();
  if (!s) return "";
  if (s.length <= 10) return "••••";
  return `${s.slice(0, 4)}••••${s.slice(-4)}`;
}

export default function Settings() {
  const [serverStatus, setServerStatus] = useState(null);
  const [browserKeys, setBrowserKeys] = useState(() => getStoredBrowserKeys());
  const [loadingKeys, setLoadingKeys] = useState(true);
  const [drafts, setDrafts] = useState({});
  const [visible, setVisible] = useState({});
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState({});
  const [testResults, setTestResults] = useState({});

  const loadKeys = useCallback(async () => {
    setLoadingKeys(true);
    setBrowserKeys(getStoredBrowserKeys());
    try {
      const data = await getPublicKeys();
      setServerStatus(data);
    } catch {
      // Even if server is temporarily unreachable, browser localStorage keys still display cleanly
      setServerStatus(null);
    } finally {
      setLoadingKeys(false);
    }
  }, []);

  useEffect(() => {
    loadKeys();
  }, [loadKeys]);

  const handleSaveAll = async (e) => {
    e.preventDefault();
    const payload = {};
    for (const p of PROVIDER_META) {
      const val = drafts[p.id];
      if (val && val.trim()) {
        payload[p.id] = val.trim();
      }
    }
    if (Object.keys(payload).length === 0) {
      toast.message("Paste at least one API key before saving");
      return;
    }

    setSaving(true);
    // 1. Always save locally in the browser so every API request carries it immediately
    const updatedBrowser = saveStoredBrowserKeys(payload);
    setBrowserKeys(updatedBrowser);

    // 2. Also encrypt & persist server-side
    try {
      const updated = await savePublicKeys(payload);
      setServerStatus(updated);
      setDrafts({});
      toast.success("API keys saved & active");
    } catch {
      setDrafts({});
      toast.success("API keys saved to browser storage");
    } finally {
      setSaving(false);
    }
  };

  const handleRemoveKey = async (providerId, label) => {
    const nextBrowser = removeStoredBrowserKey(providerId);
    setBrowserKeys(nextBrowser);
    setTestResults((prev) => {
      const next = { ...prev };
      delete next[providerId];
      return next;
    });
    try {
      const updated = await deletePublicKey(providerId);
      setServerStatus(updated);
    } catch {
      // ignore if server wasn't reachable
    }
    toast.success(`Removed ${label} key`);
  };

  const handleTestKey = async (providerId) => {
    setTesting((prev) => ({ ...prev, [providerId]: true }));
    try {
      const draftVal = (drafts[providerId] || "").trim() || (browserKeys[providerId] || "").trim();
      const res = await testPublicKey(providerId, draftVal || undefined);
      setTestResults((prev) => ({ ...prev, [providerId]: res }));
      if (res.ok) toast.success(`${providerId.toUpperCase()} key verified`);
      else toast.error(res.message || "Key check failed");
    } catch (err) {
      const msg = err.response?.data?.detail || "Key test failed";
      setTestResults((prev) => ({ ...prev, [providerId]: { ok: false, message: msg } }));
      toast.error(msg);
    } finally {
      setTesting((prev) => ({ ...prev, [providerId]: false }));
    }
  };

  return (
    <div className="max-w-3xl mx-auto px-6 py-12">
      <div className="flex items-center gap-2 mb-1">
        <span className="label-tracking text-amber-500">Settings</span>
        <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 font-mono">
          <ShieldCheck className="w-3 h-3" /> Saved locally &amp; encrypted
        </span>
      </div>
      <h1
        className="text-4xl font-light tracking-tight mt-2 mb-2"
        style={{ fontFamily: "Outfit" }}
      >
        API Keys
      </h1>
      <p className="text-sm text-zinc-400 mb-8 max-w-xl leading-relaxed">
        Paste your own AI vendor keys below — no sign-in required. Keys save directly to your
        browser and the encrypted server store so you can test immediately.
      </p>

      <form onSubmit={handleSaveAll} className="space-y-4" data-testid="keys-vault-form">
        {loadingKeys && !serverStatus ? (
          <div className="flex items-center gap-2 text-zinc-500 py-8">
            <Loader2 className="w-4 h-4 animate-spin" /> Checking configured keys...
          </div>
        ) : (
          PROVIDER_META.map((meta) => {
            const statusRow = serverStatus?.providers?.find((p) => p.provider === meta.id);
            const localRaw = browserKeys[meta.id] || "";
            const hasLocal = Boolean(localRaw);
            const hasSavedServer = Boolean(statusRow?.saved_on_server);
            const serverFallback = Boolean(statusRow?.server_fallback);
            const hint = hasLocal ? maskLocal(localRaw) : statusRow?.hint || "";
            const isConfigured = hasLocal || hasSavedServer;
            const testState = testResults[meta.id];
            const isVis = Boolean(visible[meta.id]);
            const draftVal = drafts[meta.id] || "";

            return (
              <div
                key={meta.id}
                data-testid={`key-card-${meta.id}`}
                className="border border-zinc-800 bg-[#141414] rounded-md p-5"
              >
                <div className="flex items-start justify-between gap-3 flex-wrap mb-2">
                  <div>
                    <div className="flex items-center gap-2 flex-wrap">
                      <KeyRound className="w-4 h-4 text-amber-500" />
                      <span className="text-sm font-medium text-zinc-100" style={{ fontFamily: "Outfit" }}>
                        {meta.label}
                      </span>
                      {meta.required && (
                        <span className="text-[10px] uppercase font-mono px-1.5 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-400">
                          Required
                        </span>
                      )}
                      {isConfigured ? (
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-emerald-400">
                          Active · {hint}
                        </span>
                      ) : serverFallback ? (
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-zinc-800 border border-zinc-700 text-zinc-300">
                          Server env configured
                        </span>
                      ) : (
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-zinc-500">
                          Not set
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-zinc-500 mt-1">{meta.desc}</p>
                  </div>
                  <a
                    href={meta.docsUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] text-amber-400 hover:underline flex-shrink-0"
                  >
                    Get key <ExternalLink className="w-3 h-3" />
                  </a>
                </div>

                <div className="flex items-center gap-2 mt-3">
                  <div className="relative flex-1">
                    <input
                      type={isVis ? "text" : "password"}
                      value={draftVal}
                      onChange={(e) =>
                        setDrafts((prev) => ({ ...prev, [meta.id]: e.target.value }))
                      }
                      placeholder={
                        isConfigured
                          ? `Saved (${hint}) — paste a new key to replace`
                          : meta.placeholder
                      }
                      autoComplete="off"
                      data-testid={`key-input-${meta.id}`}
                      className="w-full bg-[#0a0a0a] border border-zinc-800 focus:border-amber-500 outline-none rounded pl-3 pr-9 py-2 text-xs font-mono text-zinc-200 transition-colors"
                    />
                    <button
                      type="button"
                      onClick={() =>
                        setVisible((prev) => ({ ...prev, [meta.id]: !isVis }))
                      }
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-zinc-500 hover:text-zinc-300"
                      title={isVis ? "Hide key" : "Show key"}
                    >
                      {isVis ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                    </button>
                  </div>

                  <button
                    type="button"
                    onClick={() => handleTestKey(meta.id)}
                    disabled={Boolean(testing[meta.id]) || (!draftVal.trim() && !isConfigured)}
                    data-testid={`test-key-${meta.id}`}
                    className="px-3 py-2 rounded border border-zinc-800 hover:border-amber-500/50 text-xs text-zinc-300 hover:text-amber-400 disabled:opacity-40 transition-colors flex items-center gap-1.5"
                  >
                    {testing[meta.id] ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}
                    Test
                  </button>

                  {isConfigured && (
                    <button
                      type="button"
                      onClick={() => handleRemoveKey(meta.id, meta.label)}
                      data-testid={`delete-key-${meta.id}`}
                      className="p-2 rounded border border-zinc-800 hover:border-rose-500/40 text-zinc-500 hover:text-rose-400 transition-colors"
                      title="Remove saved key"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>

                {testState && (
                  <div
                    className={`mt-2 flex items-center gap-1.5 text-xs ${
                      testState.ok ? "text-emerald-400" : "text-rose-400"
                    }`}
                  >
                    {testState.ok ? (
                      <CheckCircle2 className="w-3.5 h-3.5" />
                    ) : (
                      <XCircle className="w-3.5 h-3.5" />
                    )}
                    <span>{testState.message}</span>
                  </div>
                )}
              </div>
            );
          })
        )}

        <div className="flex items-center justify-between pt-2 gap-4 flex-wrap">
          <p className="text-[11px] text-zinc-500">
            Keys stored here automatically power transcription, art direction, and image generation.
          </p>
          <button
            type="submit"
            disabled={saving}
            data-testid="save-keys-btn"
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded bg-amber-500 hover:bg-amber-400 text-black font-medium text-sm disabled:opacity-40 transition-colors"
          >
            {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Save className="w-4 h-4" />}
            Save API Keys
          </button>
        </div>
      </form>
    </div>
  );
}
