import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/context/AuthContext";
import {
  claimGuestProjects,
  deleteAccountKey,
  getAccountKeys,
  saveAccountKeys,
  testAccountKey,
} from "@/lib/api";
import { toast } from "sonner";
import {
  CheckCircle2,
  Eye,
  EyeOff,
  ExternalLink,
  FolderInput,
  KeyRound,
  Loader2,
  LogOut,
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

export default function Settings() {
  const { user, authLoading, login, register, logout } = useAuth();

  // Auth form state
  const [authTab, setAuthTab] = useState("login"); // "login" | "register"
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [authBusy, setAuthBusy] = useState(false);

  // API keys vault state
  const [vault, setVault] = useState(null);
  const [loadingKeys, setLoadingKeys] = useState(false);
  const [drafts, setDrafts] = useState({});
  const [visible, setVisible] = useState({});
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState({});
  const [testResults, setTestResults] = useState({});
  const [claiming, setClaiming] = useState(false);

  const loadKeys = useCallback(async () => {
    if (!user) {
      setVault(null);
      return;
    }
    setLoadingKeys(true);
    try {
      const data = await getAccountKeys();
      setVault(data);
    } catch {
      toast.error("Failed to load account API keys");
    } finally {
      setLoadingKeys(false);
    }
  }, [user]);

  useEffect(() => {
    loadKeys();
  }, [loadKeys]);

  const handleAuthSubmit = async (e) => {
    e.preventDefault();
    if (!email.trim() || !password) {
      toast.error("Please enter your email and password");
      return;
    }
    setAuthBusy(true);
    try {
      if (authTab === "login") {
        await login({ email: email.trim(), password });
        toast.success("Signed in");
      } else {
        if (password.length < 8) {
          toast.error("Password must be at least 8 characters");
          setAuthBusy(false);
          return;
        }
        await register({ email: email.trim(), password, name: name.trim() });
        toast.success("Account created — you can now save your API keys");
      }
      setPassword("");
    } catch (err) {
      toast.error(err.response?.data?.detail || "Authentication failed");
    } finally {
      setAuthBusy(false);
    }
  };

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
      toast.message("Enter at least one new API key to save");
      return;
    }
    setSaving(true);
    try {
      const updated = await saveAccountKeys(payload);
      setVault(updated);
      setDrafts({});
      toast.success("API keys encrypted and saved to your account");
    } catch (err) {
      toast.error(err.response?.data?.detail || "Failed to save keys");
    } finally {
      setSaving(false);
    }
  };

  const handleRemoveKey = async (providerId, label) => {
    try {
      const updated = await deleteAccountKey(providerId);
      setVault(updated);
      setTestResults((prev) => {
        const next = { ...prev };
        delete next[providerId];
        return next;
      });
      toast.success(`Removed saved ${label} key`);
    } catch {
      toast.error("Failed to remove key");
    }
  };

  const handleTestKey = async (providerId) => {
    setTesting((prev) => ({ ...prev, [providerId]: true }));
    try {
      const draftVal = (drafts[providerId] || "").trim();
      const res = await testAccountKey(providerId, draftVal || undefined);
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

  const handleClaim = async () => {
    setClaiming(true);
    try {
      const res = await claimGuestProjects();
      if (res.claimed > 0) {
        toast.success(`Moved ${res.claimed} local guest project(s) into your account`);
      } else {
        toast.message("No unclaimed local projects found");
      }
    } catch (err) {
      toast.error(err.response?.data?.detail || "Could not import local projects");
    } finally {
      setClaiming(false);
    }
  };

  const handleLogout = async () => {
    await logout();
    setDrafts({});
    setTestResults({});
    toast.success("Signed out");
  };

  if (authLoading) {
    return (
      <div className="max-w-3xl mx-auto px-6 py-12 text-zinc-400 flex items-center gap-2">
        <Loader2 className="w-4 h-4 animate-spin" /> Loading account...
      </div>
    );
  }

  return (
    <div className="max-w-3xl mx-auto px-6 py-12">
      <span className="label-tracking text-amber-500">Account &amp; Vault</span>
      <h1
        className="text-4xl font-light tracking-tight mt-2 mb-2"
        style={{ fontFamily: "Outfit" }}
      >
        Personal API Keys &amp; Settings
      </h1>
      <p className="text-sm text-zinc-400 mb-8 max-w-xl leading-relaxed">
        Store your own AI vendor API keys securely inside your SonicVision account. Keys are
        encrypted at rest and never sent back to your browser after saving.
      </p>

      {!user ? (
        <div
          className="border border-zinc-800 bg-[#141414] rounded-md p-6 sm:p-8 max-w-lg"
          data-testid="auth-card"
        >
          <div className="inline-flex rounded-md border border-zinc-800 bg-[#0a0a0a] p-1 mb-6">
            <button
              type="button"
              onClick={() => setAuthTab("login")}
              data-testid="auth-login-tab"
              className={`px-4 py-2 rounded text-xs font-medium transition-colors ${
                authTab === "login"
                  ? "bg-amber-500 text-black"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              Sign in
            </button>
            <button
              type="button"
              onClick={() => setAuthTab("register")}
              data-testid="auth-register-tab"
              className={`px-4 py-2 rounded text-xs font-medium transition-colors ${
                authTab === "register"
                  ? "bg-amber-500 text-black"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              Create account
            </button>
          </div>

          <form onSubmit={handleAuthSubmit} className="space-y-4">
            {authTab === "register" && (
              <div>
                <label className="label-tracking block mb-2">Display name</label>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Alex"
                  data-testid="auth-name-input"
                  className="w-full bg-[#0a0a0a] border border-zinc-800 focus:border-amber-500 outline-none rounded px-4 py-2.5 text-sm transition-colors"
                />
              </div>
            )}
            <div>
              <label className="label-tracking block mb-2">Email</label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                data-testid="auth-email-input"
                className="w-full bg-[#0a0a0a] border border-zinc-800 focus:border-amber-500 outline-none rounded px-4 py-2.5 text-sm transition-colors"
              />
            </div>
            <div>
              <label className="label-tracking block mb-2">Password</label>
              <input
                type="password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="At least 8 characters"
                data-testid="auth-password-input"
                className="w-full bg-[#0a0a0a] border border-zinc-800 focus:border-amber-500 outline-none rounded px-4 py-2.5 text-sm transition-colors"
              />
            </div>
            <button
              type="submit"
              disabled={authBusy}
              data-testid="auth-submit-btn"
              className="w-full inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded bg-amber-500 hover:bg-amber-400 text-black font-medium text-sm disabled:opacity-40 transition-colors mt-2"
            >
              {authBusy && <Loader2 className="w-4 h-4 animate-spin" />}
              {authTab === "login" ? "Sign in to your vault" : "Create account"}
            </button>
          </form>
        </div>
      ) : (
        <div className="space-y-6">
          {/* Account profile summary */}
          <div className="border border-zinc-800 bg-[#141414] rounded-md p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div className="flex items-center gap-3.5">
              <div className="w-10 h-10 rounded-full bg-amber-500/15 border border-amber-500/40 text-amber-400 flex items-center justify-center font-medium uppercase">
                {(user.name || user.email || "U")[0]}
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-base font-medium text-zinc-100">{user.name}</span>
                  <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 font-mono">
                    <ShieldCheck className="w-3 h-3" /> Encrypted vault
                  </span>
                </div>
                <div className="text-xs text-zinc-500">{user.email}</div>
              </div>
            </div>

            <div className="flex items-center gap-2 flex-wrap">
              <button
                type="button"
                onClick={handleClaim}
                disabled={claiming}
                title="Move unclaimed local projects into this account"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-zinc-800 hover:border-zinc-700 text-xs text-zinc-300 transition-colors disabled:opacity-40"
              >
                {claiming ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FolderInput className="w-3.5 h-3.5" />}
                Import guest projects
              </button>
              <button
                type="button"
                onClick={handleLogout}
                data-testid="logout-btn"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-rose-500/30 text-rose-300 hover:bg-rose-500/10 text-xs transition-colors"
              >
                <LogOut className="w-3.5 h-3.5" /> Sign out
              </button>
            </div>
          </div>

          {/* Keys Form */}
          <form onSubmit={handleSaveAll} className="space-y-4" data-testid="keys-vault-form">
            {loadingKeys && !vault ? (
              <div className="flex items-center gap-2 text-zinc-500 py-8">
                <Loader2 className="w-4 h-4 animate-spin" /> Loading saved keys...
              </div>
            ) : (
              PROVIDER_META.map((meta) => {
                const statusRow = vault?.providers?.find((p) => p.provider === meta.id);
                const savedInAccount = statusRow?.configured_in_account;
                const hint = statusRow?.hint;
                const serverFallback = statusRow?.server_fallback;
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
                              Recommended
                            </span>
                          )}
                          {savedInAccount ? (
                            <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-emerald-400">
                              Saved · {hint}
                            </span>
                          ) : serverFallback ? (
                            <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-zinc-800 border border-zinc-700 text-zinc-300">
                              Using server default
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
                            savedInAccount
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
                        disabled={Boolean(testing[meta.id]) || (!draftVal.trim() && !savedInAccount)}
                        data-testid={`test-key-${meta.id}`}
                        className="px-3 py-2 rounded border border-zinc-800 hover:border-amber-500/50 text-xs text-zinc-300 hover:text-amber-400 disabled:opacity-40 transition-colors flex items-center gap-1.5"
                      >
                        {testing[meta.id] ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}
                        Test
                      </button>

                      {savedInAccount && (
                        <button
                          type="button"
                          onClick={() => handleRemoveKey(meta.id, meta.label)}
                          data-testid={`delete-key-${meta.id}`}
                          className="p-2 rounded border border-zinc-800 hover:border-rose-500/40 text-zinc-500 hover:text-rose-400 transition-colors"
                          title="Remove saved key from account"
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
                Your personal keys override server defaults whenever you are signed in.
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
      )}
    </div>
  );
}
